import json
import sqlite3

import httpx
import pytest

from app.catalog.metro_details import MetroDetails
from app.catalog.metro_search import ProductMatch
from app.catalog.metro_ssr import product_packing
from app.catalog.outputs import protect_prepared_output
from app.catalog.preparation import Labeler, apply_unit_conversions, metro_quantity
from app.models import NormalizedProduct
from app.shopping.calculations import purchase_quote
from scripts.import_metro_assortment import ORIGIN, SCHEMA, MetroSite, read_card
from scripts.import_metro_targeted import TARGET_SCHEMA, plan


def test_redirect_keeps_public_session_cookie(monkeypatch):
    monkeypatch.setattr("scripts.import_metro_assortment.time.sleep", lambda _: None)
    requests = []

    def handle(request):
        requests.append(request)
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow:")
        if "public_session=ready" not in request.headers.get("cookie", ""):
            return httpx.Response(
                307, headers={"Location": str(request.url), "Set-Cookie": "public_session=ready; Path=/"}
            )
        product = {
            "@type": "Product",
            "name": "Сахар, 1кг",
            "sku": 42,
            "offers": {"price": 99, "priceCurrency": "RUB"},
        }
        return httpx.Response(
            200, text='<script type="application/ld+json">' + json.dumps(product) + "</script>"
        )

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        result = MetroSite(client).card(ORIGIN + "/products/sahar-1kg")
    assert result["state"] == "imported"
    assert json.loads(result["raw_json"])["sku"] == 42
    assert len(requests) == 3


def test_primary_price_unit_requires_matching_price_and_ignores_recommendations():
    details = MetroDetails()
    details.feed("""<div><span class="product-price__unit">/кг</span>
    <span class="style--product-page-major-actual"><span>199.90</span>
    <meta itemprop="price" content="199.90"><meta itemprop="priceCurrency" content="RUB">
    <span class="product-price__unit">/кг</span></span>
    <div class="style--product-page-ingredients"><h4>Состав</h4><div>Яблоки.</div><button>Полное описание</button></div></div>""")
    assert details.facts(19990)["price_unit"]["unit"] == "кг"
    assert details.facts(9900)["price_unit"] is None
    assert details.facts(19990)["composition"] == "Яблоки."
    raw = {"title": "Яблоки весовые ~1кг", "price_kopecks": 19990, "display_facts": details.facts(19990)}
    quantity = metro_quantity(raw)
    assert (quantity["sale_unit"], quantity["package_amount"], quantity["package_unit"]) == ("kg", 1000, "g")
    raw["price_kopecks"] = 9900
    assert metro_quantity(raw)["package_amount"] is None


def test_parser_retains_jsonld_and_composition_after_head():
    product = {
        "@type": "Product",
        "sku": 1,
        "name": "Соль, 1кг",
        "offers": {"price": 30, "priceCurrency": "RUB"},
    }
    html = (
        '<script type="application/ld+json">'
        + json.dumps(product)
        + '</script><div class="product-page-ingredients">Состав <span>Соль.</span></div>'
    )
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, text=html))) as client:
        response = client.get(ORIGIN + "/products/salt")
        result = read_card(response)
    assert json.loads(result["display_json"])["composition"] == "Соль."
    assert json.loads(result["raw_json"]) == product


def test_target_queue_uses_ingredient_aliases_and_is_repeatable(tmp_path):
    product = NormalizedProduct(
        product_id="butter",
        name="Масло топленое",
        unit="g",
        base_amount=100,
        nutrition=None,
        cost=None,
        restrictions="",
    )
    with sqlite3.connect(tmp_path / "metro.sqlite") as db:
        db.executescript(SCHEMA + TARGET_SCHEMA)
        urls = [
            ORIGIN + "/products/" + slug
            for slug in ("maslo-toplenoye-200g", "maslo-slivochnoye-180g", "shampun-500ml", "maslo-gkhi-200g")
        ]
        db.executemany("INSERT INTO cards(url) VALUES(?)", [(u,) for u in urls])
        args = ({"butter": product}, {"butter": 239}, {}, set(), Labeler({"butter": product}), 12)
        first = plan(db, *args)
        assert first["ingredients"] == 1
        chosen = {r[0] for r in db.execute("SELECT url FROM target_urls")}
        assert urls[0] in chosen and urls[1] not in chosen and urls[2] not in chosen
        assert plan(db, *args) == first


def test_legacy_export_cannot_replace_prepared_resources(tmp_path):
    (tmp_path / "data").mkdir()
    with sqlite3.connect(tmp_path / "data/sources.sqlite") as db:
        db.execute("CREATE TABLE metadata(key TEXT,value TEXT)")
        db.execute("INSERT INTO metadata VALUES('store_catalog_version','1')")
    with pytest.raises(ValueError, match="подготовленный выпуск"):
        protect_prepared_output(tmp_path, tmp_path / "src/app/catalog/metro_snapshot.json")
    protect_prepared_output(tmp_path, tmp_path / "raw-metro.json")


def test_state_lemmatization_does_not_require_literal_prepared_word():
    names = ["Укроп замороженный", "Свекла приготовленная", "Картофель отварной приготовленный"]
    products = {
        name: NormalizedProduct(
            product_id=name, name=name, unit="g", base_amount=100, nutrition=None, cost=None, restrictions=""
        )
        for name in names
    }
    labeler = Labeler(products)
    assert labeler.label("Укроп быстрозамороженный, 250г").product_id == "Укроп замороженный"
    assert labeler.label("Свекла вареная, 500г").product_id == "Свекла приготовленная"
    assert labeler.label("Картофель отварной, 500г").product_id == "Картофель отварной приготовленный"
    assert labeler.label("Картофель вареный кубики, 500г").product_id == "Картофель отварной приготовленный"
    assert labeler.label("Картофель запеченный, 500г").product_id is None
    assert labeler.label("Укроп свежий, 50г").product_id is None
    assert Labeler.states("Печень куриная охлажденная") == set()
    assert Labeler.states("Вареники замороженные") == {"frozen"}
    assert Labeler.states("Варенье клубничное") == set()
    assert Labeler.states("Говядина для гриля охлажденная") == set()


def test_source_attributes_and_juice_composition_protect_variant():
    names = ["Молоко", "Сок лимонный", "Брокколи замороженные", "Паприка", "Семга соленая"]
    products = {
        name: NormalizedProduct(
            product_id=name, name=name, unit="g", base_amount=100, nutrition=None, cost=None, restrictions=""
        )
        for name in names
    }
    labeler = Labeler(products)
    assert labeler.label("Молоко, 1л", facts={"attributes": ["Без лактозы Да"]}).product_id is None
    assert labeler.label("Молоко, 1л", facts={"attributes": ["Без лактозы Нет"]}).product_id == "Молоко"
    assert labeler.label("Молоко, 1л", facts={"attributes": ["Вид Козье"]}).product_id is None
    assert (
        labeler.label(
            "Сок лимона концентрированный, 200мл", facts={"composition": "Вода, сок лимона 20%."}
        ).product_id
        is None
    )
    assert (
        labeler.label(
            "Сок лимона, 1л",
            facts={
                "attributes": ["Тип Концентрат сока"],
                "composition": "Лимонный сок из концентрата 99,9%, антиоксидант.",
            },
        ).product_id
        == "Сок лимонный"
    )
    assert (
        labeler.label("Капуста брокколи, 400г", facts={"categories": ["Замороженные овощи"]}).product_id
        == "Брокколи замороженные"
    )
    assert (
        labeler.label("Капуста брокколи свежая, 400г", facts={"categories": ["Замороженные овощи"]}).status
        == "needs_review"
    )
    assert (
        labeler.label(
            "Паприка молотая, 40г", facts={"categories": ["Бакалея, консервация", "Специи"]}
        ).product_id
        == "Паприка"
    )
    assert (
        labeler.label(
            "Семга слабосоленая, 200г", facts={"categories": ["Рыба соленая и копченая"]}
        ).product_id
        == "Семга соленая"
    )


def test_sourced_conversion_keeps_original_package_unit():
    product = NormalizedProduct(
        product_id="juice",
        name="Сок лимонный",
        unit="g",
        base_amount=100,
        nutrition=None,
        cost=None,
        restrictions="",
    )
    row = {
        "product_id": "juice",
        "expected_unit": "g",
        "from_unit": "ml",
        "conversion": {
            "factor": 1.03,
            "source_url": "https://example.org/primary",
            "note": "Справочная оценка для обычного сока",
        },
    }
    assert apply_unit_conversions({"juice": product}, [row]) == {"juice"}
    card = ProductMatch(
        sku_id="metro:1",
        title="Сок, 200мл",
        price_rub=100,
        store="metro",
        package_amount=200,
        package_unit="ml",
    )
    quote = purchase_quote(203, "g", card, product.conversions["ml"])
    assert quote["quantity"] == 1 and quote["covered_amount"] == 206
    assert card.package_unit == "ml" and product.unit == "g"
    with pytest.raises(ValueError, match="заменить"):
        apply_unit_conversions({"juice": product}, [row | {"conversion": row["conversion"] | {"factor": 2}}])


def test_ssr_packing_requires_same_product_price_and_full_unit_without_execution():
    script = 'window.__NUXT__=(function(a,b,c){dangerousFunction();return{fetch:{"CatalogProductPage:0":{pageData:{article:a,name:b,packing:{size:c,type:"кг"},stocks:[{prices_per_unit:{price:100}}]}}}}}(42,"Яблоки",1));'
    result = product_packing(script, "42", "Яблоки", 10000)
    assert result["price_unit"]["unit"] == "кг"
    assert product_packing(script, "43", "Яблоки", 10000) is None
    assert product_packing(script, "42", "Яблоки", 2500) is None
    assert product_packing(script, "42", "Другой товар", 10000) is None
    assert product_packing(script.replace(",1));", ",0.25));"), "42", "Яблоки", 10000)["price_unit"] is None
    assert product_packing("window.__NUXT__={};", "42", "Яблоки", 10000) is None


def test_explicit_types_and_meat_cuts_do_not_become_generic_cheese_or_kitchenware():
    names = ["Тофу", "Тофу копченый", "Сыр", "Брынза", "Говядина", "Судак замороженный"]
    products = {
        name: NormalizedProduct(
            product_id=name, name=name, unit="g", base_amount=100, nutrition=None, cost=None, restrictions=""
        )
        for name in names
    }
    labeler = Labeler(products)
    assert labeler.label("Сыр Тофу, 250г").product_id == "Тофу"
    assert labeler.label("Продукт соевый Тофу шелковый, 160г").product_id == "Тофу"
    assert labeler.label("Тофу копченый, 250г").product_id == "Тофу копченый"
    assert labeler.label("Сыр Сербская брынза, 220г").product_id == "Брынза"
    assert labeler.label("Лопатка говяжья охлажденная").product_id == "Говядина"
    assert labeler.label("Лопатка кухонная силиконовая").category == "nonfood"
    assert labeler.label("Печень говяжья").product_id is None
    assert labeler.label("Лопатка говяжья в маринаде").product_id is None
    assert labeler.label("Судак филе с кожей замороженный").product_id == "Судак замороженный"
    assert labeler.label("Судак с овощами замороженный, 400г").product_id is None


def test_leading_explicit_package_and_conflicting_price_unit():
    raw = {"title": "500Г БРЫНЗА ОВЕЧЬЯ HS", "price_kopecks": 40000}
    quantity = metro_quantity(raw)
    assert (quantity["package_amount"], quantity["package_unit"]) == (500, "g")
    raw["display_facts"] = {"quantity_conflict": True}
    assert metro_quantity(raw)["package_amount"] is None


def test_implicit_frozen_categories_and_explicit_cheese_sort():
    names = [
        "Мороженое",
        "Картофель фри",
        "Фрикадельки",
        "Камамбер",
        "Сыр",
        "Краб консервированный",
        "Грудинка свиная копченая",
        "Цукаты",
        "Арахис приготовленный",
    ]
    products = {
        name: NormalizedProduct(
            product_id=name, name=name, unit="g", base_amount=100, nutrition=None, cost=None, restrictions=""
        )
        for name in names
    }
    labeler = Labeler(products)
    assert labeler.label("Мороженое пломбир, 450г").product_id == "Мороженое"
    assert labeler.label("Картофель фри замороженный, 1кг").product_id == "Картофель фри"
    assert labeler.label("Фрикадельки мясные замороженные, 500г").product_id == "Фрикадельки"
    assert (
        labeler.label("Сыр нуар Камамбер, 130г", facts={"attributes": ["Сорт Камамбер"]}).product_id
        == "Камамбер"
    )
    assert (
        labeler.label("Сыр плавленый Камамбер, 130г", facts={"attributes": ["Сорт Камамбер"]}).product_id
        is None
    )
    assert (
        labeler.label(
            "Краб в собственном соку, 250г", facts={"attributes": ["Способ обработки Соленый"]}
        ).product_id
        == "Краб консервированный"
    )
    assert labeler.label("Цукаты, 800г", facts={"attributes": ["Тип Сухофрукты"]}).product_id == "Цукаты"
    assert labeler.label("Арахис жареный с солью, 120г").product_id == "Арахис приготовленный"
    assert labeler.label("Арахис жареный с медом, 120г").product_id is None
    assert Labeler.states("Суп быстрого приготовления") == set()
    assert Labeler.states("Свекла приготовленная") == {"cooked"}
    assert metro_quantity({"title": "500г Брынза, 600г"})["package_amount"] is None


@pytest.mark.parametrize(
    "state",
    [
        {"blocked": "1", "paused_reason": "HTTP 403"},
        {"cooldown_until": "2099-12-19T13:00:00+00:00", "paused_reason": "HTTP 429"},
        {
            "cooldown_until": "2099-12-19T13:00:00+00:00",
            "paused_at": "2099-12-19T12:59:30+00:00",
            "paused_reason": "ConnectTimeout",
        },
    ],
)
def test_source_stop_cannot_be_bypassed_by_network_retry(tmp_path, state):
    from scripts.import_metro_targeted import collect

    with sqlite3.connect(tmp_path / "cache.sqlite") as db:
        db.row_factory = sqlite3.Row
        db.executescript(SCHEMA + TARGET_SCHEMA)
        db.executemany("INSERT INTO metadata VALUES(?,?)", state.items())
        result = collect(db, tmp_path / "absent-root", limit=10, retry_network=True)
        assert result["processed"] == 0
        assert result["source_stop"] == state["paused_reason"]
        assert dict(db.execute("SELECT key,value FROM metadata")) == state


def test_manual_binding_rechecks_composition_and_declared_kind():
    from app.catalog.preparation import Label, reviewed_label

    raw = {
        "sku": "42",
        "title": "Пюре Клубника, 1кг",
        "source_url": "https://online.metro-cc.ru/products/puree",
        "display_facts": {"composition": "Клубника, сахар.", "attributes": ["Способ обработки Пюре"]},
    }
    decision = {
        "product_id": "berry",
        "expected_title": raw["title"],
        "source_url": raw["source_url"],
        "reason": "Подтверждён ягодный состав с сахаром.",
        "expected_composition": "Клубника, сахар.",
        "expected_attributes": ["Способ обработки Пюре"],
    }
    label = Label("food", "unmapped", None, "Неоднозначный продукт")
    assert reviewed_label(raw, label, {"berry": object()}, decision).product_id == "berry"
    raw["display_facts"]["composition"] = "Клубника."
    with pytest.raises(ValueError, match="повторной проверки"):
        reviewed_label(raw, label, {"berry": object()}, decision)
    raw["display_facts"]["composition"] = "Клубника, сахар."
    raw["display_facts"]["attributes"] = []
    with pytest.raises(ValueError, match="повторной проверки"):
        reviewed_label(raw, label, {"berry": object()}, decision)


def test_ingredient_keywords_do_not_accept_pastry_cocoa_butter_or_instant_ready_food():
    names = [
        "Пекан",
        "Какао",
        "Курица",
        "Сгущенное молоко",
        "Сухофрукты",
        "Картофельное пюре приготовленное",
        "Мука безглютеновая смесь",
        "Колбаски замороженные",
        "Ягодная смесь замороженная",
        "Тыквенные семечки",
    ]
    products = {
        name: NormalizedProduct(
            product_id=name, name=name, unit="g", base_amount=100, nutrition=None, cost=None, restrictions=""
        )
        for name in names
    }
    labeler = Labeler(products)
    for title in [
        "Пекан кленовый, 85г",
        "Какао масло, 3кг",
        "Курица заливная, 250г",
        "Сгущенка кокосовая растительная, 320г",
        "Сухофрукты в шоколаде, 500г",
        "Смесь безглютеновая Кокосовый торт, 500г",
        "Колбаски Beyond Meat растительные замороженные, 400г",
        "Ягодная смесь облепиховый чай с имбирем замороженная, 250г",
        "Семечки тыквенные Ж/С, 300г",
    ]:
        assert labeler.label(title).product_id is None, title
    assert (
        labeler.label(
            "Пюре картофельное жареные лисички, 40г",
            facts={"attributes": ["Тип Пюре быстрого приготовления"]},
        ).product_id
        is None
    )
    assert labeler.label("Какао-порошок, 100г").product_id == "Какао"
    assert (
        labeler.label("Мука Универсальная безглютеновая смесь, 500г").product_id == "Мука безглютеновая смесь"
    )
    assert metro_quantity({"title": "Макрурус замороженный, 0,7-1кг"})["package_amount"] is None
    assert metro_quantity({"title": "Сибас охлажденный, 800-1000г"})["package_amount"] is None


def test_variable_piece_count_does_not_remove_explicit_total_mass():
    quantity = metro_quantity({"title": "Тесто Фило 11-13шт замороженное, 500г"})
    assert (quantity["package_amount"], quantity["package_unit"]) == (500, "g")


def test_juice_dilution_and_dry_mustard_are_not_ready_ingredients():
    names = ["Сок лимонный", "Горчица"]
    products = {
        name: NormalizedProduct(
            product_id=name, name=name, unit="g", base_amount=100, nutrition=None, cost=None, restrictions=""
        )
        for name in names
    }
    labeler = Labeler(products)
    assert (
        labeler.label(
            "Сок лимонный, 500мл", facts={"composition": "Вода, сок лимона 20%, кислота."}
        ).product_id
        is None
    )
    assert labeler.label("Горчица сухая порошок, 100г").product_id is None
    assert labeler.label("Горчица столовая, 200г").product_id == "Горчица"


def test_ssr_identical_stock_facts_are_not_a_unit_conflict():
    script = 'window.__NUXT__=(function(a){return{fetch:{"CatalogProductPage:0":{pageData:{article:a,name:"Рыба",packing:{size:1,type:"кг"},stocks:[{prices_per_unit:{price:100}},{prices_per_unit:{price:100}}]}}}}}(42));'
    assert product_packing(script, "42", "Рыба", 10000)["price_unit"]["unit"] == "кг"


def test_queue_prefers_product_word_over_similar_brand(tmp_path):
    product = NormalizedProduct(
        product_id="milk",
        name="Простокваша",
        unit="g",
        base_amount=100,
        nutrition=None,
        cost=None,
        restrictions="",
    )
    urls = [ORIGIN + "/products/prostokvashino-5-200g", ORIGIN + "/products/prostokvasha-vologzhanka-27-470g"]
    with sqlite3.connect(tmp_path / "cache.sqlite") as db:
        db.executescript(SCHEMA + TARGET_SCHEMA)
        db.executemany("INSERT INTO cards(url) VALUES(?)", [(url,) for url in urls])
        plan(db, {"milk": product}, {"milk": 2}, {}, set(), Labeler({"milk": product}), 1)
        assert db.execute("SELECT url FROM target_urls").fetchone()[0] == urls[1]
