import argparse
import asyncio
import hashlib
import json
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import ExitStack, closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import unquote

import httpx

from app.catalog.metro_search import ProductMatch
from app.catalog.metro_ssr import VERSION as SSR_VERSION
from app.catalog.preparation import (
    SPECIAL,
    STATE_IDENTITY,
    Label,
    Labeler,
    apply_unit_conversions,
    metro_quantity,
    metro_raw,
    reviewed_label,
)
from app.catalog.store import Catalog
from app.models import NormalizedProduct, Recipe
from app.shopping.calculations import purchase_quote
from scripts.import_metro_assortment import (
    DEFAULT_DB,
    SCHEMA,
    USER_AGENT,
    CardUnavailable,
    MetroSite,
    Paused,
    metadata,
    retry_until,
)
from scripts.prepare_multistore_catalog import metro_input

ROOT = Path(__file__).resolve().parents[1]
TARGET_SCHEMA = """
CREATE TABLE IF NOT EXISTS target_urls(
 product_id TEXT NOT NULL,url TEXT NOT NULL,rank INTEGER NOT NULL,
 PRIMARY KEY(product_id,url));
CREATE TABLE IF NOT EXISTS card_documents(
 url TEXT PRIMARY KEY,raw_json TEXT NOT NULL,display_json TEXT NOT NULL,
 sha256 TEXT NOT NULL,observed_at TEXT NOT NULL,context TEXT NOT NULL);
"""
TRANSLIT = dict(
    zip(
        "абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
        (
            "a",
            "b",
            "v",
            "g",
            "d",
            "e",
            "e",
            "zh",
            "z",
            "i",
            "i",
            "k",
            "l",
            "m",
            "n",
            "o",
            "p",
            "r",
            "s",
            "t",
            "u",
            "f",
            "h",
            "ts",
            "ch",
            "sh",
            "sch",
            "",
            "y",
            "",
            "e",
            "yu",
            "ya",
        ),
        strict=True,
    )
)
STATE_WORDS = re.compile(STATE_IDENTITY.pattern + r"|отварн|жарен|запечен|запечь")
STATE_HINTS = {
    "frozen": ("zamorozh", "-sm-", "-s-m-"),
    "canned": ("konserv", "marinov", "-v-soku", "-v-masle", "rassole"),
    "dried": ("sushen", "vialen"),
    "cooked": ("varen", "otvar", "zapech", "zharen", "gril"),
    "smoked": ("kopch",),
    "salted": ("solen",),
}


def latin(value: str) -> str:
    """Приводит варианты транслитерации METRO к сопоставимому виду.

    :param value: Русское слово либо URL
    :return: Упрощённая транслитерация только для поиска кандидатов
    """
    value = "".join(TRANSLIT.get(c, c) for c in value.lower().replace("ё", "е"))
    for before, after in (("shch", "sch"), ("kh", "h"), ("ts", "c"), ("yo", "o"), ("j", "i"), ("y", "i")):
        value = value.replace(before, after)
    value = re.sub(r"([a-z])\1+", r"\1", value)
    return value


def read_overrides(root: Path) -> dict:
    """Читает проверенные ручные связи, не допуская двух решений для одного SKU.

    :param root: Репозиторий
    :return: Решения по исходному артикулу METRO
    """
    path = root / "scripts/metro_link_overrides.json"
    rows = json.loads(path.read_text()) if path.exists() else []
    result = {row["sku"]: row for row in rows}
    if len(result) != len(rows):
        raise ValueError("Повторный SKU в ручных подтверждениях METRO")
    return result


async def inputs(root: Path, metro_db: Path | None = None) -> tuple[
    dict[str, NormalizedProduct], list[Recipe], dict[str, int], dict[str, list[ProductMatch]], set[str]
]:
    """Читает продукты, рецепты и прежние принятые карточки без сети.

    :param root: Репозиторий
    :param metro_db: Необязательный кэш новых наблюдений METRO
    :return: Продукты, рецепты, частоты, карточки и рассчитываемые продукты
    """
    catalog = Catalog(*(root / f"data/{n}.sqlite" for n in ("recipes", "products", "sources")))
    await catalog.validate()
    products, recipes = await catalog.products(), await catalog.all()
    conversions = root / "scripts/store_unit_conversions.json"
    apply_unit_conversions(products, json.loads(conversions.read_text()) if conversions.exists() else [])
    frequency = Counter(pid for r in recipes for pid in {i.product_id for i in r.ingredients})
    cards = defaultdict(list)
    labeler = Labeler(products)
    overrides = read_overrides(root)
    seeds = {
        row["url"]: row["product_id"]
        for row in json.loads((root / "scripts/metro_demo_sources.json").read_text())
    }
    for raw in metro_input(root, metro_db):
        label = labeler.label(raw["title"], raw.get("brand"), raw.get("display_facts"))
        if raw["source_url"] in seeds:
            label = Label("food", "accepted", seeds[raw["source_url"]], "Прежнее проверенное соответствие")
        label = reviewed_label(raw, label, products, overrides.get(raw["sku"]))
        if label.product_id:
            cards[label.product_id].append(
                ProductMatch(
                    sku_id="metro:" + raw["sku"],
                    title=raw["title"],
                    price_rub=raw["price_kopecks"] / 100 if raw["price_kopecks"] else None,
                    source_url=raw["source_url"],
                    availability=raw.get("availability"),
                    price_observed_at=raw["observed_at"],
                    store="metro",
                    **metro_quantity(raw),
                )
            )
    covered = {pid for pid, rows in cards.items() if any(quotable(products[pid], row) for row in rows)}
    return products, recipes, frequency, cards, covered


def quotable(product: NormalizedProduct, card: ProductMatch) -> bool:
    """Проверяет расчёт количества тем же способом, что покупки.

    :param product: Общий продукт
    :param card: Наблюдавшийся товар
    :return: Можно ли рассчитать покупку
    """
    sku = card.priced_product()
    return bool(sku and purchase_quote(1, product.unit, sku, product.conversions.get(sku.package_unit)))


def plan(
    db: sqlite3.Connection,
    products: dict[str, NormalizedProduct],
    frequency: dict[str, int],
    cards: dict[str, list[ProductMatch]],
    covered: set[str],
    labeler: Labeler,
    per_ingredient: int,
    seeds: list[dict] | None = None,
) -> dict:
    """Выбирает URL по ингредиентам и алиасам, не принимая связи по URL.

    :param db: База обнаруженных ссылок
    :param products: Общие продукты
    :param frequency: Число затронутых рецептов
    :param cards: Прежние принятые карточки
    :param covered: Уже рассчитываемые продукты
    :param labeler: Лемматизатор и правила семантической проверки
    :param per_ingredient: Верхний предел кандидатов одного ингредиента
    :param seeds: Явно найденные первичные URL; это кандидаты, не принятые связи
    :return: Счётчики целевой очереди
    """
    urls = [r[0] for r in db.execute("SELECT url FROM cards WHERE current=1 ORDER BY url")]
    vocabulary = defaultdict(set)
    tokens = []
    for n, url in enumerate(urls):
        words = latin(unquote(url.rsplit("/", 1)[-1])).split("-")
        tokens.append(words)
        for word in set(words):
            vocabulary[word].add(n)
    roots_cache = {}

    def candidates(root: str) -> set:
        if root not in roots_cache:
            roots_cache[root] = set().union(
                *(
                    ids
                    for word, ids in vocabulary.items()
                    if word.startswith(root)
                    and (len(root) > 3 or re.fullmatch(re.escape(root) + r"(?:a|i|u|om|e)?(?:\d.*)?", word))
                )
            )
        return roots_cache[root]

    queued = []
    for pid in sorted(set(frequency) - covered, key=lambda p: (-frequency[p], p)):
        name = products[pid].name
        possible = set()
        aliases = [name, *SPECIAL.get(name, [])]
        patterns = []
        whole_patterns = []
        for alias in aliases:
            words = [
                w
                for w in re.findall(r"[а-яё]+", alias.lower().replace("ё", "е"))
                if not STATE_WORDS.search(w) and w not in {"с", "из", "для", "без", "и"}
            ]
            if not words:
                continue
            roots = [
                latin(w[:-2] if len(w) > 6 else w[:-1] if len(w) > 4 and w[-1] in "аоеыуя" else w)
                for w in words
            ]
            found = set.intersection(*(candidates(w) for w in roots))
            possible |= found
            patterns.append(roots)
            whole_patterns.append([latin(word) for word in words])
        state = labeler.states(name)

        def rank(n: int) -> tuple:
            text = "-".join(tokens[n])
            position = min((text.find(p[0]) for p in patterns if p[0] in text), default=1000)
            found_states = {key for key, words in STATE_HINTS.items() if any(word in text for word in words)}
            state_penalty = 0 if state <= found_states else 1
            if found_states - state:
                state_penalty += 1
            pack_hint = bool(re.search(r"\d+(?:kg|g|ml|l|sht)(?:-|$)", text))
            unit_pattern = {"g": r"(?:kg|g|gr)", "ml": r"(?:ml|l)", "pcs": r"sht"}[products[pid].unit]
            unit_hint = bool(re.search(r"\d+" + unit_pattern + r"(?:-|$)", text))
            whole_match = any(set(pattern) <= set(tokens[n]) for pattern in whole_patterns)
            return (
                state_penalty,
                not whole_match,
                not unit_hint,
                not pack_hint,
                position,
                len(urls[n]),
                urls[n],
            )

        selected = [urls[n] for n in sorted(possible, key=rank)[:per_ingredient]]
        # Повторно читаются только прежние товары, которым не хватало данных о продаже.
        previous = sorted(cards.get(pid, []), key=lambda card: (card.availability != "InStock", card.sku_id))[
            :2
        ]
        for card in reversed(previous):
            if card.source_url and card.source_url not in selected:
                selected.insert(0, card.source_url)
        for index, url in enumerate(selected[:per_ingredient]):
            db.execute("INSERT OR IGNORE INTO cards(url) VALUES(?)", (url,))
            queued.append((pid, url, index))
    with db:
        db.execute("DELETE FROM target_urls")
        db.executemany("INSERT INTO target_urls VALUES(?,?,?)", queued)
        from scripts.import_metro_assortment import PRODUCT_URL

        for row in seeds or []:
            if row["product_id"] not in frequency or not PRODUCT_URL.fullmatch(row["url"]):
                raise ValueError("Некорректный целевой URL METRO")
            db.execute("INSERT OR IGNORE INTO cards(url) VALUES(?)", (row["url"],))
            db.execute("INSERT OR REPLACE INTO target_urls VALUES(?,?,-2)", (row["product_id"], row["url"]))
            queued.append((row["product_id"], row["url"], -2))
    return {
        "ingredients": len({r[0] for r in queued}),
        "unique_urls": len({r[1] for r in queued}),
        "uncovered": len(set(frequency) - covered),
    }


def collect(db: sqlite3.Connection, root: Path, limit: int, retry_network: bool = False) -> dict:
    """Добирает карточки, прекращая поиск ингредиента после подтверждённого расчёта.

    :param db: База целевой очереди и первичных документов
    :param root: Репозиторий
    :param limit: Максимальное число новых загрузок за проход
    :param retry_network: Разрешить повтор только ConnectTimeout после минуты ожидания
    :return: Фактический результат, включая остановку источника
    """
    state = metadata(db)
    if retry_network and state.get("paused_reason") == "ConnectTimeout" and state.get("cooldown_until"):
        paused_at = (
            datetime.fromisoformat(state["paused_at"])
            if state.get("paused_at")
            else datetime.fromisoformat(state["cooldown_until"]) - timedelta(seconds=900)
        )
        if datetime.now(UTC) >= paused_at + timedelta(seconds=60):
            with db:
                db.execute("DELETE FROM metadata WHERE key='cooldown_until'")
            state = metadata(db)
    if state.get("blocked") or (
        state.get("cooldown_until") and datetime.fromisoformat(state["cooldown_until"]) > datetime.now(UTC)
    ):
        return {"processed": 0, "source_stop": state.get("paused_reason"), "model_calls": 0}
    with db:
        db.execute("DELETE FROM metadata WHERE key IN ('paused_reason','paused_at','cooldown_until')")
    products, _, frequency, _, covered = asyncio.run(
        inputs(root, Path(db.execute("PRAGMA database_list").fetchone()[2]))
    )
    labeler = Labeler(products)
    overrides = read_overrides(root)
    pending = defaultdict(list)
    for pid, url, rank in db.execute(
        "SELECT t.product_id,t.url,t.rank FROM target_urls t JOIN cards c USING(url) WHERE c.state='pending'"
    ):
        pending[pid].append((rank, url))
    jobs = sorted(
        ((rank, -frequency.get(pid, 0), pid, url) for pid, rows in pending.items() for rank, url in rows)
    )
    processed = 0
    reason = None
    failures = 0
    fields = (
        "state",
        "resolved_url",
        "observed_at",
        "status_code",
        "reason",
        "sku",
        "title",
        "brand",
        "price_kopecks",
        "availability",
        "package_amount",
        "package_unit",
    )
    with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=20, follow_redirects=False) as client:
        try:
            site = MetroSite(client)
            for _, _, pid, url in jobs:
                if processed >= limit:
                    break
                if pid in covered:
                    continue
                old = db.execute("SELECT state FROM cards WHERE url=?", (url,)).fetchone()
                if old[0] != "pending":
                    continue
                try:
                    result = site.card(url)
                    failures = 0
                except CardUnavailable as exc:
                    failures += 1
                    if failures >= 3:
                        raise Paused(str(exc), retry_until(None, 900)) from exc
                    result = {
                        "state": "unparsed",
                        "reason": f"temporary_card_failure: {exc}",
                        "observed_at": datetime.now(UTC).isoformat(),
                    }
                with db:
                    db.execute(
                        "UPDATE cards SET " + ", ".join(k + "=:" + k for k in fields) + " WHERE url=:url",
                        {k: result.get(k) for k in fields} | {"url": url},
                    )
                    if result.get("raw_json"):
                        payload = result["raw_json"]
                        context = json.dumps(
                            {"kind": "public_default", "metro_store_id": client.cookies.get("metroStoreId")},
                            sort_keys=True,
                        )
                        db.execute(
                            "INSERT OR REPLACE INTO card_documents VALUES(?,?,?,?,?,?)",
                            (
                                result.get("resolved_url") or url,
                                payload,
                                result["display_json"],
                                hashlib.sha256(payload.encode()).hexdigest(),
                                result["observed_at"],
                                context,
                            ),
                        )
                processed += 1
                if result["state"] == "imported" and result.get("sku"):
                    row = result | {"source_url": result.get("resolved_url") or url}
                    raw = metro_raw(
                        row,
                        {
                            "raw_json": result["raw_json"],
                            "display_json": result["display_json"],
                            "context": context,
                        },
                    )
                    label = reviewed_label(
                        raw,
                        labeler.label(raw["title"], raw.get("brand"), raw.get("display_facts")),
                        products,
                        overrides.get(raw["sku"]),
                    )
                    if label.product_id:
                        card = ProductMatch(
                            sku_id="metro:" + raw["sku"],
                            title=raw["title"],
                            price_rub=raw["price_kopecks"] / 100 if raw["price_kopecks"] else None,
                            store="metro",
                            **metro_quantity(raw),
                        )
                        if quotable(products[label.product_id], card):
                            covered.add(label.product_id)
                if processed % 10 == 0:
                    print(
                        json.dumps(
                            {
                                "processed": processed,
                                "covered_recipe_ingredients": len(covered & set(frequency)),
                                "last_target": products[pid].name,
                            },
                            ensure_ascii=False,
                        ),
                        flush=True,
                    )
        except Paused as exc:
            reason = str(exc)
            with db:
                db.execute("INSERT OR REPLACE INTO metadata VALUES('paused_reason',?)", (reason,))
                db.execute(
                    "INSERT OR REPLACE INTO metadata VALUES('paused_at',?)", (datetime.now(UTC).isoformat(),)
                )
                key, value = ("cooldown_until", exc.until.isoformat()) if exc.until else ("blocked", "1")
                db.execute("INSERT OR REPLACE INTO metadata VALUES(?,?)", (key, value))
        except KeyboardInterrupt:
            reason = "interrupted; completed cards preserved"
    return {
        "processed": processed,
        "covered_recipe_ingredients": len(covered & set(frequency)),
        "source_stop": reason,
        "model_calls": 0,
    }


def refresh_quantities(db: sqlite3.Connection, root: Path, limit: int) -> dict:
    """Ставит однократное обновление старых карточек без достаточной фасовки.

    :param db: Сохранённые карточки и целевая очередь
    :param root: Репозиторий
    :param limit: Верхний предел обновлений за запуск
    :return: Число выбранных карточек и ингредиентов
    """
    products, _, frequency, _, covered = asyncio.run(
        inputs(root, Path(db.execute("PRAGMA database_list").fetchone()[2]))
    )
    labeler = Labeler(products)
    overrides = read_overrides(root)
    possible = []
    for row in db.execute("SELECT a.*,d.* FROM assortment a JOIN card_documents d ON a.source_url=d.url"):
        raw = metro_raw(dict(row), dict(row))
        label = reviewed_label(
            raw,
            labeler.label(raw["title"], raw.get("brand"), raw.get("display_facts")),
            products,
            overrides.get(raw["sku"]),
        )
        if label.product_id not in frequency:
            continue
        card = ProductMatch(
            sku_id="metro:" + raw["sku"],
            title=raw["title"],
            price_rub=raw["price_kopecks"] / 100 if raw["price_kopecks"] else None,
            store="metro",
            **metro_quantity(raw),
        )
        if quotable(products[label.product_id], card):
            covered.add(label.product_id)
        elif (
            card.price_rub is not None
            and card.package_amount is None
            and raw["display_facts"].get("ssr_version") != SSR_VERSION
        ):
            possible.append((label.product_id, row["url"]))
    chosen = []
    per_product = Counter()
    for pid, url in sorted(possible, key=lambda x: (-frequency[x[0]], x[1])):
        if len(chosen) >= limit:
            break
        if pid in covered or per_product[pid] >= 2:
            continue
        per_product[pid] += 1
        chosen.append((pid, url))
    with db:
        for pid, url in chosen:
            db.execute("UPDATE cards SET state='pending' WHERE url=?", (url,))
            db.execute("INSERT OR REPLACE INTO target_urls VALUES(?,?,-1)", (pid, url))
    return {"refresh_cards": len(chosen), "ingredients": len(per_product)}


def main() -> None:
    """Планирует целевой добор либо возобновляет последовательную загрузку."""
    parser = argparse.ArgumentParser(description="Целевой добор METRO для рецептов без LLM")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("command", choices=["plan", "collect", "status", "refresh-quantities"])
    parser.add_argument("--per-ingredient", type=int, default=12)
    parser.add_argument("--limit", type=int, default=400)
    parser.add_argument(
        "--retry-network",
        action="store_true",
        help="Повторить только сетевой ConnectTimeout после минуты; не снимает запреты HTTP/Retry-After",
    )
    args = parser.parse_args()
    if args.per_ingredient < 1 or args.limit < 1:
        parser.error("Лимиты должны быть положительными")
    with closing(sqlite3.connect(args.db)) as db, ExitStack() as stack:
        if args.command != "status":
            import fcntl

            lock = stack.enter_context(args.db.with_suffix(args.db.suffix + ".lock").open("a"))
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                parser.error("Для этой базы уже выполняется импорт METRO")
        db.row_factory = sqlite3.Row
        db.executescript(SCHEMA + TARGET_SCHEMA)
        if args.command == "plan":
            products, _, frequency, cards, covered = asyncio.run(inputs(args.root, args.db))
            seed_path = args.root / "scripts/metro_target_sources.json"
            seeds = json.loads(seed_path.read_text()) if seed_path.exists() else []
            result = plan(
                db, products, frequency, cards, covered, Labeler(products), args.per_ingredient, seeds
            )
        elif args.command == "collect":
            result = collect(db, args.root, args.limit, args.retry_network)
        elif args.command == "refresh-quantities":
            result = refresh_quantities(db, args.root, args.limit)
        else:
            result = {
                "states": dict(
                    db.execute(
                        "SELECT state,count(*) FROM cards WHERE url IN (SELECT url FROM target_urls) GROUP BY state"
                    )
                ),
                "documents": db.execute("SELECT count(*) FROM card_documents").fetchone()[0],
            }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
