import argparse
import asyncio
import gzip
import hashlib
import json
import shutil
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from app.catalog.check import check_catalog
from app.catalog.market_snapshot import MetroOffer, MetroSnapshot
from app.catalog.metro_search import ITEMS, MetroSearchItem, ProductMatch
from app.catalog.preparation import (
    SPECIAL,
    VERSION,
    Label,
    Labeler,
    apply_unit_conversions,
    metro_quantity,
    metro_raw,
    reviewed_label,
)
from app.catalog.store import Catalog
from app.integrations.vkusvill import IntegrationError, parse_product
from app.shopping.calculations import purchase_quote

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT.parent / "hse_agents_runtime/metro-normalization-2026-12-19/prepared"
TARGETS = {
    **{f"{name}.sqlite": f"data/{name}.sqlite" for name in ("recipes", "products", "sources")},
    "metro_search.json.gz": "src/app/catalog/metro_search.json.gz",
    "metro_snapshot.json": "src/app/catalog/metro_snapshot.json",
}


def encoded(value: object) -> str:
    """Стабильно сериализует происхождение и разметку.

    :param value: JSON-совместимые данные
    :return: Канонический JSON
    """
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value: object) -> str:
    """Вычисляет отпечаток исходных фактов.

    :param value: Исходный JSON
    :return: SHA256
    """
    return hashlib.sha256(encoded(value).encode()).hexdigest()


def input_hashes(root: Path) -> dict[str, str]:
    """Фиксирует файлы, которые нельзя менять между подготовкой и публикацией.

    :param root: Репозиторий
    :return: Отпечатки исходного выпуска
    """
    paths = [*TARGETS.values()]
    paths += [
        path
        for path in (
            "scripts/metro_demo_sources.json",
            "scripts/metro_link_overrides.json",
            "scripts/store_unit_conversions.json",
        )
        if (root / path).exists()
    ]
    return {path: hashlib.sha256((root / path).read_bytes()).hexdigest() for path in paths}


def check_exports(output: Path) -> None:
    """Сверяет автономные ресурсы METRO с принятыми связями БД.

    :param output: Каталог проверяемого выпуска
    """
    items = ITEMS.validate_json(gzip.decompress((output / "metro_search.json.gz").read_bytes()))
    snapshot = MetroSnapshot.model_validate_json((output / "metro_snapshot.json").read_text())
    with sqlite3.connect(output / "sources.sqlite") as db:
        db.execute("ATTACH DATABASE ? AS p", (str(output / "products.sqlite"),))
        db.row_factory = sqlite3.Row
        rows = {
            row["source_sku_id"]: row
            for row in db.execute(
                "SELECT c.*,l.product_id,l.category,l.status FROM store_skus c "
                "JOIN p.store_product_links l USING(sku_id) WHERE c.store='metro'"
            )
        }
    if len(items) != len(rows) or {item.sku for item in items} != set(rows):
        raise ValueError("Поисковый ресурс потерял или продублировал METRO SKU")
    expected_offers = {}
    for item in items:
        row = rows[item.sku]
        if item.as_match().model_dump(mode="json") != json.loads(row["payload"]) or (
            item.category,
            item.product_id,
            item.label_status,
        ) != (row["category"], row["product_id"], row["status"]):
            raise ValueError("Поисковый ресурс METRO отличается от БД")
        if row["status"] == "accepted" and item.price_kopecks is not None and item.package_amount is not None:
            expected_offers[item.sku] = MetroOffer(
                product_id=row["product_id"],
                sku=item.sku,
                title=item.title,
                price_rub=item.price_kopecks / 100,
                package_amount=item.package_amount,
                package_unit=item.package_unit,
                source_url=item.source_url,
                availability=item.availability,
                observed_at=item.observed_at,
                package_basis=item.package_basis,
                sale_unit=item.sale_unit,
                composition=item.composition,
            )
    actual = {offer.sku: offer for offer in snapshot.offers}
    if len(actual) != len(snapshot.offers) or actual != expected_offers:
        raise ValueError("Расчётный ресурс METRO отличается от принятых связей БД")


async def publish(root: Path, output: Path) -> Path:
    """Публикует проверенные файлы с резервной копией и откатом при ошибке.

    Приложение с этими каталогами должно быть остановлено: замена набора не является горячей.

    :param root: Репозиторий назначения
    :param output: Подготовленный выпуск
    :return: Каталог резервной копии
    """
    report = json.loads((output / "report.json").read_text())
    if input_hashes(root) != report["input_sha256"]:
        raise ValueError("Исходный выпуск изменился после подготовки; пересоберите рабочую копию")
    checked = await check_catalog(
        Catalog(*(output / f"{name}.sqlite" for name in ("recipes", "products", "sources")))
    )
    if checked["integrity"] != "ok":
        raise ValueError("Публикация непроверенного каталога запрещена")
    check_exports(output)
    backup = output.parent / ("before-publish-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ"))
    backup.mkdir()
    staged = {}
    for name, relative in TARGETS.items():
        destination = root / relative
        shutil.copy2(destination, backup / name)
        temporary = destination.with_name(destination.name + ".next")
        shutil.copy2(output / name, temporary)
        staged[destination] = temporary
    try:
        for destination, temporary in staged.items():
            temporary.replace(destination)
        await check_catalog(
            Catalog(*(root / f"data/{name}.sqlite" for name in ("recipes", "products", "sources")))
        )
    except BaseException:
        for name, relative in TARGETS.items():
            shutil.copy2(backup / name, root / relative)
        raise
    finally:
        for temporary in staged.values():
            temporary.unlink(missing_ok=True)
    return backup


def metro_input(root: Path, metro_db: Path | None = None) -> list[dict]:
    """Читает исходники повторной подготовки либо первоначальный снимок.

    :param root: Репозиторий с тремя БД
    :param metro_db: Необязательная база новых наблюдений METRO
    :return: Все сохранённые METRO карточки без лимита 5000
    """
    with closing(sqlite3.connect(f"file:{root}/data/sources.sqlite?mode=ro", uri=True)) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='store_skus'").fetchone():
            rows = [
                json.loads(row[0])
                for row in db.execute(
                    "SELECT raw_payload FROM store_skus WHERE store='metro' ORDER BY sku_id"
                )
            ]
        else:
            rows = json.loads(gzip.decompress((root / "src/app/catalog/metro_search.json.gz").read_bytes()))
    by_id = {row["sku"]: row for row in rows}
    snapshot = json.loads((root / "src/app/catalog/metro_snapshot.json").read_text())
    for offer in snapshot["offers"]:
        by_id.setdefault(
            offer["sku"],
            {
                "sku": offer["sku"],
                "title": offer["title"],
                "brand": None,
                "price_kopecks": round(offer["price_rub"] * 100),
                "availability": "InStock",
                "package_amount": offer["package_amount"],
                "package_unit": offer["package_unit"],
                "source_url": offer["source_url"],
                "observed_at": snapshot["observed_at"],
            },
        )
    if metro_db:
        with closing(sqlite3.connect(metro_db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            documents = {}
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='card_documents'").fetchone():
                documents = {r["url"]: dict(r) for r in db.execute("SELECT * FROM card_documents")}
            for row in db.execute("SELECT * FROM assortment WHERE sku IS NOT NULL"):
                document = documents.get(row["source_url"])
                if (
                    document
                    and hashlib.sha256(document["raw_json"].encode()).hexdigest() != document["sha256"]
                ):
                    raise ValueError("Повреждён исходный JSON-LD METRO")
                raw = metro_raw(dict(row), document)
                before = by_id.get(raw["sku"])
                if before is None or datetime.fromisoformat(
                    raw["observed_at"].replace("Z", "+00:00")
                ) > datetime.fromisoformat(before["observed_at"].replace("Z", "+00:00")):
                    by_id[raw["sku"]] = raw
    return [by_id[key] for key in sorted(by_id)]


def write_tables(output: Path, cards: list[dict], labels: list[dict], release: str) -> None:
    """Записывает согласованные таблицы двух магазинов в рабочие копии БД.

    :param output: Каталог рабочих копий
    :param cards: Нормализованные и исходные карточки
    :param labels: Все статусы сопоставления
    :param release: Устойчивый ID выпуска
    """
    with sqlite3.connect(output / "sources.sqlite") as db:
        db.executescript("""
          CREATE TABLE IF NOT EXISTS store_sku_observations(
            sku_id TEXT NOT NULL,raw_sha256 TEXT NOT NULL,observed_at TEXT,
            raw_payload TEXT NOT NULL,PRIMARY KEY(sku_id,raw_sha256));
          CREATE TABLE IF NOT EXISTS store_skus(
            sku_id TEXT PRIMARY KEY, store TEXT NOT NULL CHECK(store IN ('vkusvill','metro')),
            source_sku_id TEXT NOT NULL, payload TEXT NOT NULL, raw_payload TEXT NOT NULL,
            raw_sha256 TEXT NOT NULL, observed_at TEXT, source_url TEXT,
            UNIQUE(store,source_sku_id));
        """)
        db.execute(
            "INSERT OR IGNORE INTO store_sku_observations SELECT sku_id,raw_sha256,observed_at,raw_payload FROM store_skus WHERE store='metro'"
        )
        db.execute("DELETE FROM store_skus")
        db.executemany(
            "INSERT INTO store_skus VALUES(:sku_id,:store,:source_sku_id,:payload,:raw_payload,:raw_sha256,:observed_at,:source_url)",
            cards,
        )
        db.executemany(
            "INSERT OR IGNORE INTO store_sku_observations VALUES(:sku_id,:raw_sha256,:observed_at,:raw_payload)",
            [row for row in cards if row["store"] == "metro"],
        )
    with sqlite3.connect(output / "products.sqlite") as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript("""
          CREATE TABLE IF NOT EXISTS store_product_links(
            sku_id TEXT PRIMARY KEY, store TEXT NOT NULL CHECK(store IN ('vkusvill','metro')),
            product_id TEXT REFERENCES products(product_id), category TEXT NOT NULL
              CHECK(category IN ('food','nonfood','pet','alcohol','unknown')),
            status TEXT NOT NULL CHECK(status IN ('accepted','needs_review','unmapped','excluded')),
            evidence TEXT NOT NULL,
            CHECK((status='accepted' AND product_id IS NOT NULL AND category='food')
              OR (status!='accepted' AND product_id IS NULL)));
          CREATE INDEX IF NOT EXISTS store_product_lookup ON store_product_links(store,product_id,status);
          DELETE FROM store_product_links;
        """)
        db.executemany(
            "INSERT INTO store_product_links VALUES(:sku_id,:store,:product_id,:category,:status,:evidence)",
            labels,
        )
    for name in ("recipes", "products", "sources"):
        with sqlite3.connect(output / f"{name}.sqlite") as db:
            db.execute("INSERT OR REPLACE INTO metadata VALUES('release_id',?)", (release,))
            db.execute("INSERT OR REPLACE INTO metadata VALUES('store_catalog_version','1')")


async def prepare(root: Path, output: Path, metro_db: Path | None = None) -> dict:
    """Подготавливает выпуск и производные ресурсы без сети и LLM.

    :param root: Исходный репозиторий
    :param output: Отдельный каталог результата
    :param metro_db: База новых наблюдений, объединяемых по SKU и времени
    :return: Проверенный отчёт
    """
    if output.resolve() == (root / "data").resolve():
        raise ValueError("Подготовка требует отдельный каталог")
    original_hashes = input_hashes(root)
    output.mkdir(parents=True, exist_ok=True)
    source = Catalog(*(root / f"data/{name}.sqlite" for name in ("recipes", "products", "sources")))
    await source.validate()
    products = await source.products()
    conversion_payloads = {}
    conversion_path = root / "scripts/store_unit_conversions.json"
    changed = apply_unit_conversions(
        products, json.loads(conversion_path.read_text()) if conversion_path.exists() else []
    )
    with closing(sqlite3.connect(root / "data/products.sqlite")) as db:
        for pid in changed:
            payload = json.loads(
                db.execute("SELECT payload FROM products WHERE product_id=?", (pid,)).fetchone()[0]
            )
            payload["conversions"] = {
                unit: value.model_dump(mode="json") for unit, value in products[pid].conversions.items()
            }
            conversion_payloads[pid] = encoded(payload)
    labeler = Labeler(products)
    with sqlite3.connect(f"file:{root}/data/products.sqlite?mode=ro", uri=True) as db:
        legacy = dict(db.execute("SELECT sku_id,product_id FROM product_skus"))
    with sqlite3.connect(f"file:{root}/data/sources.sqlite?mode=ro", uri=True) as db:
        vv_raw = [
            (sid, json.loads(payload))
            for sid, payload in db.execute("SELECT sku_id,payload FROM catalog_skus ORDER BY sku_id")
        ]
        observed = db.execute("SELECT value FROM metadata WHERE key='snapshot_date'").fetchone()
    vv_models = []
    for sid, raw in vv_raw:
        try:
            vv_models.append(parse_product(raw))
        except IntegrationError:
            continue
    vv_models = {row.sku_id: row for row in await source.enrich_skus(vv_models)}
    cards, labels, search_rows, offers = [], [], [], []

    def append(store: str, sid: str, raw: dict, model: ProductMatch, label: Label) -> None:
        sku_id = model.sku_id
        cards.append(
            dict(
                sku_id=sku_id,
                store=store,
                source_sku_id=sid,
                payload=model.model_dump_json(),
                raw_payload=encoded(raw),
                raw_sha256=digest(raw),
                observed_at=model.price_observed_at or raw.get("observed_at"),
                source_url=model.source_url,
            )
        )
        labels.append(
            dict(
                sku_id=sku_id,
                store=store,
                product_id=label.product_id,
                category=label.category,
                status=label.status,
                evidence=encoded(asdict(label) | {"rule_version": VERSION, "source_sha256": digest(raw)}),
            )
        )

    for sid, raw in vv_raw:
        old = vv_models.get(sid)
        label = (
            Label("food", "accepted", legacy[sid], "Принятая связь прежнего каталога ВкусВилла")
            if sid in legacy
            else labeler.label(raw["name"])
        )
        if sid not in legacy and label.status == "accepted":
            label = Label(
                "food", "unmapped", None, "Не добавлять новых связей ВкусВилла при подготовке METRO"
            )
        model = (
            ProductMatch(**old.model_dump(), store="vkusvill")
            if old
            else ProductMatch(
                sku_id=sid, title=raw["name"], price_rub=None, store="vkusvill", source_url=raw.get("url")
            )
        )
        model.price_observed_at = observed[0] if observed else None
        append("vkusvill", sid, raw, model, label)
    seeds = {
        row["url"]: row["product_id"]
        for row in json.loads((root / "scripts/metro_demo_sources.json").read_text())
    }
    overrides_path = root / "scripts/metro_link_overrides.json"
    override_rows = json.loads(overrides_path.read_text()) if overrides_path.exists() else []
    overrides = {row["sku"]: row for row in override_rows}
    if len(overrides) != len(override_rows):
        raise ValueError("Повторный SKU в ручных подтверждениях METRO")
    for raw in metro_input(root, metro_db):
        label = labeler.label(raw["title"], raw.get("brand"), raw.get("display_facts"))
        if raw["source_url"] in seeds:
            label = Label(
                "food", "accepted", seeds[raw["source_url"]], "Сохранено ранее проверенное соответствие METRO"
            )
        label = reviewed_label(raw, label, products, overrides.get(raw["sku"]))
        quantity = metro_quantity(raw)
        amount, unit, basis = quantity["package_amount"], quantity["package_unit"], quantity["package_basis"]
        terms = []
        if label.product_id:
            name = products[label.product_id].name
            terms = [name, *SPECIAL.get(name, [])]
            if name == "Молоко":
                terms += ["молоко коровье питьевое обычное"]
        normalized = (
            {k: v for k, v in raw.items() if k in MetroSearchItem.model_fields}
            | quantity
            | {
                "composition": (raw.get("display_facts") or {}).get("composition"),
                "category": label.category,
                "label_status": label.status,
                "product_id": label.product_id,
                "search_terms": terms,
            }
        )
        item = ITEMS.validate_python([normalized])[0]
        model = item.as_match()
        append("metro", raw["sku"], raw, model, label)
        search_rows.append(item)
        if label.status == "accepted" and model.price_rub is not None and amount is not None:
            offers.append(
                MetroOffer(
                    product_id=label.product_id,
                    sku=raw["sku"],
                    title=raw["title"],
                    price_rub=model.price_rub,
                    package_amount=amount,
                    package_unit=unit,
                    source_url=raw["source_url"],
                    availability=raw.get("availability"),
                    observed_at=raw["observed_at"],
                    package_basis=basis,
                    sale_unit=quantity["sale_unit"],
                    composition=normalized["composition"],
                )
            )
    release = (
        "multistore-"
        + digest(
            {
                "cards": cards,
                "labels": labels,
                "conversions": {
                    pid: {unit: value.model_dump(mode="json") for unit, value in product.conversions.items()}
                    for pid, product in products.items()
                    if product.conversions
                },
            }
        )[:20]
    )
    for name in ("recipes", "products", "sources"):
        shutil.copy2(root / f"data/{name}.sqlite", output / f"{name}.sqlite")
    with sqlite3.connect(output / "products.sqlite") as db:
        db.executemany(
            "UPDATE products SET payload=? WHERE product_id=?",
            [(payload, pid) for pid, payload in conversion_payloads.items()],
        )
    write_tables(output, cards, labels, release)
    (output / "metro_search.json.gz").write_bytes(gzip.compress(ITEMS.dump_json(search_rows), mtime=0))
    snapshot = MetroSnapshot(observed_at=max(row.observed_at for row in offers), offers=offers)
    (output / "metro_snapshot.json").write_text(snapshot.model_dump_json(indent=2) + "\n")
    check_exports(output)
    checked = await check_catalog(
        Catalog(*(output / f"{name}.sqlite" for name in ("recipes", "products", "sources")))
    )
    recipes = await source.all()
    used = {item.product_id for recipe in recipes for item in recipe.ingredients}
    by_sku = {row["sku_id"]: ProductMatch.model_validate_json(row["payload"]) for row in cards}
    coverage = {}
    coverage_sets = {}
    for store, available_only in (("vkusvill", False), ("metro", False), ("metro_in_stock", True)):
        covered = set()
        for label in labels:
            if label["store"] != store.removesuffix("_in_stock") or label["status"] != "accepted":
                continue
            model = by_sku[label["sku_id"]]
            product = products[label["product_id"]]
            priced = model.priced_product()
            if (
                priced is not None
                and (not available_only or model.availability == "InStock")
                and purchase_quote(1, product.unit, priced, product.conversions.get(model.package_unit))
            ):
                covered.add(product.product_id)
        coverage[store] = {
            "recipe_ingredients": len(covered & used),
            "total_recipe_ingredients": len(used),
            "fully_quotable_recipes": sum(
                all(item.product_id in covered for item in recipe.ingredients) for recipe in recipes
            ),
            "total_recipes": len(recipes),
        }
        coverage_sets[store] = covered & used
    frequency = Counter(pid for recipe in recipes for pid in {i.product_id for i in recipe.ingredients})
    attempts = {}
    if metro_db:
        with closing(sqlite3.connect(metro_db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='target_urls'").fetchone():
                for row in db.execute(
                    "SELECT t.product_id,c.url,c.state,c.reason,c.title,c.price_kopecks,c.availability FROM target_urls t JOIN cards c USING(url) ORDER BY t.rank,c.url"
                ):
                    attempts.setdefault(row["product_id"], []).append(
                        {k: row[k] for k in row.keys() if k != "product_id"}
                    )
    accepted = {}
    pending = {}
    for label in labels:
        if label["store"] != "metro":
            continue
        if label["status"] == "accepted":
            accepted.setdefault(label["product_id"], []).append(by_sku[label["sku_id"]])
        else:
            for pid in json.loads(label["evidence"]).get("candidates", []):
                pending.setdefault(pid, []).append(label["sku_id"])
    ingredient_report = []
    for pid in sorted(used, key=lambda pid: (-frequency[pid], pid)):
        rows = accepted.get(pid, [])
        if pid in coverage_sets["metro"]:
            reason = None
        elif not rows:
            reason = (
                "Нет принятой связи; требуется проверка кандидатов"
                if pending.get(pid)
                else "Нет принятого товара"
            )
        elif not any(row.price_rub is not None for row in rows):
            reason = "Цена неизвестна"
        elif not any(row.package_amount is not None for row in rows):
            reason = "Не подтверждены фасовка или единица продажи"
        else:
            reason = "Нет подтверждённого пересчёта единиц товара в единицы продукта"
        ingredient_report.append(
            {
                "product_id": pid,
                "name": products[pid].name,
                "recipe_count": frequency[pid],
                "vkusvill_quotable": pid in coverage_sets["vkusvill"],
                "metro_quotable": pid in coverage_sets["metro"],
                "metro_in_stock_quotable": pid in coverage_sets["metro_in_stock"],
                "metro_accepted_skus": [row.sku_id for row in rows],
                "metro_reason": reason,
                "review_candidates": pending.get(pid, []),
                "source_attempts": attempts.get(pid, []),
            }
        )
    (output / "coverage_ingredients.json").write_text(
        json.dumps(ingredient_report, ensure_ascii=False, indent=2) + "\n"
    )
    (output / "metro_coverage_gaps.json").write_text(
        json.dumps(
            [row for row in ingredient_report if not row["metro_quotable"]], ensure_ascii=False, indent=2
        )
        + "\n"
    )
    review = [
        {
            "sku_id": row["sku_id"],
            "category": row["category"],
            "status": row["status"],
            "title": by_sku[row["sku_id"]].title,
            "source_url": by_sku[row["sku_id"]].source_url,
            "evidence": json.loads(row["evidence"]),
        }
        for row in labels
        if row["store"] == "metro" and row["status"] in {"needs_review", "unmapped"}
    ]
    (output / "metro_review.json").write_text(json.dumps(review, ensure_ascii=False, indent=2) + "\n")
    report = {
        "release_id": release,
        "cards": dict(Counter(r["store"] for r in cards)),
        "metro_labels": dict(
            Counter(r["category"] + ":" + r["status"] for r in labels if r["store"] == "metro")
        ),
        "metro_accepted_products": len(
            {r["product_id"] for r in labels if r["store"] == "metro" and r["status"] == "accepted"}
        ),
        "metro_priced_quantity_offers": len(offers),
        "metro_calculable_offers": sum(
            bool(
                purchase_quote(
                    1,
                    products[offer.product_id].unit,
                    offer.as_product(snapshot.observed_at),
                    products[offer.product_id].conversions.get(offer.package_unit),
                )
            )
            for offer in offers
        ),
        "integrity": checked["integrity"],
        "model_calls": 0,
        "product_conversion_updates": sorted(conversion_payloads),
        "input_sha256": original_hashes,
        "coverage": coverage,
        "parity_with_vkusvill": coverage_sets["vkusvill"] <= coverage_sets["metro"],
        "vkusvill_ingredients_missing_in_metro": len(coverage_sets["vkusvill"] - coverage_sets["metro"]),
    }
    (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return report


def main() -> None:
    """Готовит выпуск и по флагу публикует его с резервной копией."""
    parser = argparse.ArgumentParser(description="Нормализовать каталоги магазинов без сети и LLM")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--metro-db", type=Path, help="Слить новые наблюдения METRO по SKU и времени")
    parser.add_argument(
        "--publish",
        action="store_true",
        help="После проверки заменить основной выпуск; приложение должно быть остановлено",
    )
    args = parser.parse_args()
    root, output = args.root.resolve(), args.output.resolve()
    report = asyncio.run(prepare(root, output, args.metro_db))
    if args.publish:
        report["backup"] = str(asyncio.run(publish(root, output)))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
