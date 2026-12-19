import gzip
import hashlib
import json
import shutil
import sqlite3

import pytest

from app.catalog.check import check_catalog
from app.catalog.metro_search import ITEMS, MetroSearch
from app.catalog.preparation import Labeler, package
from app.models import NormalizedProduct
from app.shopping.comparison import compare_recipe
from app.shopping.service import Shopper
from app.web.inventory import purchase_amount
from scripts.import_metro_assortment import SCHEMA
from scripts.import_metro_targeted import TARGET_SCHEMA
from scripts.prepare_multistore_catalog import check_exports, input_hashes, prepare, publish


@pytest.mark.parametrize(
    "title,amount,unit",
    [
        ("Вода 5л x 2 шт", 10000, "ml"),
        ("Вода 24 x 330мл", 7920, "ml"),
        ("Рис 900г х 4 шт", 3600, "g"),
        ("Чай (1.8г x 20шт), 36г", 36, "g"),
        ("Шоколад (5г х 20шт), 100г х 2 шт", 200, "g"),
        ("Шоколад 92г 5шт", 460, "g"),
        ("Яйцо 20шт", 20, "pcs"),
        ("Молоко 0,93 л", 930, "ml"),
    ],
)
def test_complete_purchase_package(title, amount, unit):
    assert package(title)[:2] == (amount, unit)


@pytest.mark.parametrize("title", ["Говядина ~900г", "Бананы весовые", "Без фасовки", "Чай (2г x 20шт), 55г"])
def test_unconfirmed_or_conflicting_amount_is_not_invented(title):
    assert package(title)[:2] == (None, None)


def test_labels_preserve_food_type_state_and_nonfood_boundaries():
    names = [
        "Молоко",
        "Сгущенное молоко",
        "Шампиньоны",
        "Шампиньоны консервированные",
        "Сахар",
        "Соль",
        "Мука",
        "Творог",
        "Картофель",
        "Морковь",
        "Лук репчатый",
        "Шоколад молочный",
    ]
    labeler = Labeler(
        {
            name: NormalizedProduct(
                product_id=name,
                name=name,
                unit="g",
                base_amount=100,
                nutrition=None,
                cost=None,
                restrictions="",
            )
            for name in names
        }
    )
    assert labeler.label("Молоко Parmalat ультрапастеризованное 1.8%, 1л", "Parmalat").product_id == "Молоко"
    assert labeler.label("Молоко сгущенное с сахаром 8.5%, 380г").product_id == "Сгущенное молоко"
    assert labeler.label("Молоко кокосовое, 1л").product_id is None
    assert labeler.label("Молоко без лактозы, 1л").product_id is None
    assert labeler.label("Молоко сухое, 500г").product_id is None
    assert labeler.label("Грибы шампиньоны маринованные, 500г").product_id == "Шампиньоны консервированные"
    assert labeler.label("Грибы шампиньоны замороженные, 500г").product_id is None
    assert labeler.label("Напиток Ананас натуральный, 330мл").product_id is None
    for title in ["Соль для ванн, 1кг", "Банка Сахар, 500мл", "Корм для кошек с творогом, 100г"]:
        assert labeler.label(title).status == "excluded"
    assert labeler.label("Йогурт без сахара, 200г").product_id != "Сахар"
    assert labeler.label("Мука миндальная, 500г").product_id != "Мука"
    for title in [
        "Картофель Батат фиолетовый, 400г",
        "Морковь по-корейски, 300г",
        "Лук репчатый карамелизированный, 230г",
        "Творог вишня-черешня, 150г",
        "Шоколад молочный с орехами, 100г",
    ]:
        assert labeler.label(title).product_id is None


@pytest.fixture
async def prepared_release(catalog, tmp_path):
    root = tmp_path / "repo"
    (root / "data").mkdir(parents=True)
    (root / "scripts").mkdir()
    resources = root / "src/app/catalog"
    resources.mkdir(parents=True)
    for name, source in zip(
        ("recipes", "products", "sources"),
        (catalog.recipes_path, catalog.products_path, catalog.sources_path),
        strict=True,
    ):
        shutil.copy2(source, root / f"data/{name}.sqlite")
    native = {
        "id": 42,
        "name": "Овсянка, 500г",
        "price": {"current": 100},
        "unit": "шт",
        "weight": {"unit": "кг", "value": 0.5},
    }
    with sqlite3.connect(root / "data/sources.sqlite") as db:
        db.execute("INSERT INTO catalog_skus VALUES(?,?)", ("42", json.dumps(native)))
    with sqlite3.connect(root / "data/products.sqlite") as db:
        db.execute("INSERT INTO product_skus VALUES('oats','42')")
    raw = [
        {
            "sku": "42",
            "title": "Овсянка, 500г",
            "brand": None,
            "price_kopecks": 9900,
            "availability": "InStock",
            "package_amount": 500,
            "package_unit": "g",
            "source_url": "https://online.metro-cc.ru/products/oats-500g",
            "observed_at": "2026-12-17T14:00:00Z",
        },
        {
            "sku": "43",
            "title": "Шампунь с молоком, 500мл",
            "brand": None,
            "price_kopecks": 10000,
            "availability": "InStock",
            "package_amount": 500,
            "package_unit": "ml",
            "source_url": "https://online.metro-cc.ru/products/shampoo",
            "observed_at": "2026-12-17T14:00:00Z",
        },
    ]
    raw.append(
        raw[0]
        | {
            "sku": "44",
            "price_kopecks": 1000,
            "availability": "OutOfStock",
            "source_url": "https://online.metro-cc.ru/products/oats-other-brand",
        }
    )
    (resources / "metro_search.json.gz").write_bytes(gzip.compress(json.dumps(raw).encode()))
    (resources / "metro_snapshot.json").write_text('{"offers":[]}')
    (root / "scripts/metro_demo_sources.json").write_text("[]")
    first = tmp_path / "first"
    report = await prepare(root, first)
    prepared = type(catalog)(*(first / f"{name}.sqlite" for name in ("recipes", "products", "sources")))
    return root, first, prepared, report, native


async def test_prepared_release_is_repeatable_and_keeps_raw_vkusvill(prepared_release, tmp_path):
    root, first, prepared, report, native = prepared_release
    assert report["cards"] == {"vkusvill": 1, "metro": 3}
    assert await prepared.source_skus("oats") == [native]
    assert (await prepared.store_cards("oats", "metro"))[0].sku_id == "metro:42"
    assert (await prepared.store_cards("oats", "vkusvill"))[0].sku_id == "42"
    assert await prepared.store_product_ids("metro:43") == set()
    assert (await check_catalog(prepared))["store_catalog"]["metro:excluded"] == 1
    backup = await publish(root, first)
    assert (backup / "sources.sqlite").is_file()
    assert (await prepare(root, tmp_path / "second"))["release_id"] == report["release_id"]


async def test_prepared_links_feed_quotes_cart_and_inventory_without_network(prepared_release, monkeypatch):
    _, first, prepared, _, _ = prepared_release
    index = MetroSearch(ITEMS.validate_json(gzip.decompress((first / "metro_search.json.gz").read_bytes())))
    monkeypatch.setattr("app.shopping.service.search_metro", index.search)
    shopper = Shopper(None, prepared, None, None)
    product = (await prepared.products())["oats"]
    cards = await shopper.metro_options(product, "")
    assert [card.sku_id for card in cards] == ["metro:42"]
    assert await shopper.metro_options(product, "несуществующий бренд") == []
    comparison = await compare_recipe(prepared, "r1", 1)
    assert comparison.stores[1].matched == 1
    assert comparison.stores[1].items[0].product.sku_id == "metro:44"
    assert await purchase_amount(
        prepared, "metro:42", [{"packages": 2, "product": cards[0].model_dump()}]
    ) == ("oats", 1000)
    assert (
        await purchase_amount(prepared, "metro:43", [{"packages": 1, "product": cards[0].model_dump()}])
        is None
    )
    assert index.search("шампунь") == []
    assert index.search("metro:43")[0].title.startswith("Шампунь")


@pytest.mark.parametrize(
    "database,statement,message",
    [
        ("sources", "UPDATE store_skus SET raw_payload='{}' WHERE sku_id='metro:42'", "Повреждён исходник"),
        ("sources", "UPDATE store_skus SET store='vkusvill' WHERE sku_id='metro:44'", "изоляция"),
        (
            "sources",
            "UPDATE store_skus SET payload=json_set(payload,'$.price_rub',1) WHERE sku_id='metro:42'",
            "факты METRO",
        ),
        (
            "products",
            "UPDATE store_product_links SET product_id='missing' WHERE sku_id='metro:42'",
            "внутренние ссылки",
        ),
        ("products", "UPDATE store_product_links SET evidence='{}' WHERE sku_id='metro:42'", "доказательств"),
        ("products", "DELETE FROM store_product_links WHERE sku_id='metro:42'", "Не все"),
    ],
)
async def test_catalog_rejects_damaged_store_data(prepared_release, database, statement, message):
    _, first, prepared, _, _ = prepared_release
    with sqlite3.connect(first / f"{database}.sqlite") as db:
        db.execute(statement)
    with pytest.raises(ValueError, match=message):
        await check_catalog(prepared)


async def test_publication_rolls_back_partial_replacement(prepared_release, monkeypatch):
    from pathlib import Path

    root, first, _, _, _ = prepared_release
    before = input_hashes(root)
    original = Path.replace

    def fail_products(self, target):
        if self.name == "products.sqlite.next":
            raise OSError("test interrupted publication")
        return original(self, target)

    monkeypatch.setattr(Path, "replace", fail_products)
    with pytest.raises(OSError, match="interrupted publication"):
        await publish(root, first)
    assert input_hashes(root) == before
    assert not list(root.rglob("*.next"))


async def test_exports_must_match_accepted_database_links(prepared_release):
    _, first, _, _, _ = prepared_release
    path = first / "metro_snapshot.json"
    snapshot = json.loads(path.read_text())
    snapshot["offers"][0]["price_rub"] += 1
    path.write_text(json.dumps(snapshot))
    with pytest.raises(ValueError, match="ресурс METRO отличается"):
        check_exports(first)


async def test_new_observation_merges_keeps_history_and_manual_decision(prepared_release, tmp_path):
    root, first, _, _, _ = prepared_release
    await publish(root, first)
    path = root / "scripts/metro_link_overrides.json"
    path.write_text(
        json.dumps(
            [
                {
                    "sku": "42",
                    "product_id": "oats",
                    "expected_title": "Овсянка, 500г",
                    "source_url": "https://online.metro-cc.ru/products/oats-500g",
                    "reason": "Проверены вид продукта и фасовка",
                }
            ]
        )
    )
    cache = tmp_path / "import.sqlite"
    raw_json = json.dumps(
        {
            "@type": "Product",
            "sku": 42,
            "name": "Овсянка, 500г",
            "offers": {"price": 88, "priceCurrency": "RUB"},
        }
    )
    with sqlite3.connect(cache) as db:
        db.executescript(SCHEMA + TARGET_SCHEMA)
        db.execute(
            "INSERT INTO cards(url,state,resolved_url,observed_at,sku,title,price_kopecks,availability,package_amount,package_unit) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                "https://online.metro-cc.ru/products/oats-500g",
                "imported",
                "https://online.metro-cc.ru/products/oats-500g",
                "2026-12-19T13:00:00Z",
                "42",
                "Овсянка, 500г",
                8800,
                "InStock",
                500,
                "g",
            ),
        )
        db.execute(
            "INSERT INTO card_documents VALUES(?,?,?,?,?,?)",
            (
                "https://online.metro-cc.ru/products/oats-500g",
                raw_json,
                json.dumps({"composition": "Овсяные хлопья.", "price_unit": None}),
                hashlib.sha256(raw_json.encode()).hexdigest(),
                "2026-12-19T13:00:00Z",
                "{}",
            ),
        )
    output = tmp_path / "updated"
    report = await prepare(root, output, cache)
    assert report["cards"]["metro"] == 3
    with sqlite3.connect(output / "sources.sqlite") as db:
        assert (
            db.execute("SELECT count(*) FROM store_sku_observations WHERE sku_id='metro:42'").fetchone()[0]
            == 2
        )
        current = json.loads(
            db.execute("SELECT payload FROM store_skus WHERE sku_id='metro:42'").fetchone()[0]
        )
        assert current["price_rub"] == 88 and current["composition"] == "Овсяные хлопья."
    with sqlite3.connect(output / "products.sqlite") as db:
        assert (
            "Ручная проверка"
            in db.execute("SELECT evidence FROM store_product_links WHERE sku_id='metro:42'").fetchone()[0]
        )
    await publish(root, output)
    assert (await prepare(root, tmp_path / "repeated", cache))["release_id"] == report["release_id"]
    decision = json.loads(path.read_text())
    decision[0]["expected_title"] = "Другое сырьё"
    path.write_text(json.dumps(decision))
    with pytest.raises(ValueError, match="повторной проверки"):
        await prepare(root, tmp_path / "invalid", cache)
