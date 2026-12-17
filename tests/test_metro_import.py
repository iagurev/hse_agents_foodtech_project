import json

import pytest

from scripts.import_metro_catalog import parse_card

URL = "https://online.metro-cc.ru/products/test-123"


def card(name, *, availability="InStock", currency="RUB"):
    product = {
        "@type": "Product",
        "name": name,
        "sku": 123,
        "offers": {
            "priceCurrency": currency,
            "price": "99.90",
            "availability": f"https://schema.org/{availability}",
        },
    }
    return f'<script type="application/ld+json">{json.dumps(product, ensure_ascii=False)}</script>'


@pytest.mark.parametrize(
    "name,amount,unit",
    [("Яйцо С1, 20шт", 20, "pcs"), ("Молоко 2,5%, 0,93 л", 930, "ml"), ("Соль, 1 кг", 1000, "g")],
)
def test_metro_import_reads_public_card(name, amount, unit):
    offer = parse_card(card(name), "ingredient", URL)
    assert (offer.price_rub, offer.package_amount, offer.package_unit) == (99.9, amount, unit)
    assert (offer.product_id, offer.sku, offer.source_url) == ("ingredient", "123", URL)


@pytest.mark.parametrize(
    "html",
    [
        card("Соль, 1 кг", availability="OutOfStock"),
        card("Соль, 1 кг", currency="USD"),
        card("Соль, 4 × 20 г"),
    ],
)
def test_metro_import_refuses_unknown_purchase_quantities_or_prices(html):
    with pytest.raises(ValueError):
        parse_card(html, "ingredient", URL)
