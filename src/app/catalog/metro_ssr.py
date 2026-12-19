import math
import re
from decimal import Decimal, InvalidOperation

import chompjs

IIFE = re.compile(r"^window\.__NUXT__=\(function\(([A-Za-z0-9_$,]+)\)\{")
PAGE = re.compile(r'["\']CatalogProductPage:\d+["\']:\{pageData:')
VERSION = "nuxt-product-v2"


def product_packing(script: str, sku: str, title: str, price: int | None) -> dict | None:
    """Читает данные основного товара из SSR как литералы, не исполняя JavaScript.

    Проверяются артикул, название, цена за единицу и размер одной единицы продажи.
    Неизвестный формат или цена за дробную часть кг не превращаются в цену за кг.

    :param script: Публичный window.__NUXT__ из HTML карточки
    :param sku: Артикул основного Product JSON-LD
    :param title: Название основного Product JSON-LD
    :param price: Его цена в копейках
    :return: Проверенные первичные факты либо None
    """
    header = IIFE.match(script)
    if not header or not PAGE.search(script):
        return None
    try:
        body, arguments = script[header.end() :].rsplit("}(", 1)
        if not arguments.endswith("));"):
            return None
        values = chompjs.parse_js_object("[" + arguments[:-3] + "]")
        parameters = header[1].split(",")
        if len(parameters) != len(values) or len(parameters) > 10000:
            return None
        bindings = dict(zip(parameters, values, strict=True))

        def resolve(value: object, depth: int = 0) -> object:
            if depth > 20:
                raise ValueError("SSR depth limit")
            if isinstance(value, str):
                return bindings.get(value, value)
            if isinstance(value, list):
                return [resolve(v, depth + 1) for v in value]
            if isinstance(value, dict):
                return {k: resolve(v, depth + 1) for k, v in value.items()}
            return value

        matches = []
        for marker in PAGE.finditer(body):
            tail = body[marker.end() :]
            if not tail.startswith("{"):
                continue
            data = chompjs.parse_js_object(tail)
            if not isinstance(data, dict):
                continue
            article, name = resolve(data.get("article")), resolve(data.get("name"))
            if str(article) != sku or not isinstance(name, str) or name.strip() != title:
                continue
            packing = resolve(data.get("packing"))
            stocks = resolve(data.get("stocks"))
            if not isinstance(packing, dict) or not isinstance(stocks, list):
                continue
            unit = packing.get("type")
            size = packing.get("size")
            if (
                unit not in {"кг", "л", "шт"}
                or type(size) not in {int, float}
                or not math.isfinite(size)
                or size <= 0
            ):
                continue
            for stock in stocks:
                if not isinstance(stock, dict):
                    continue
                unit_price = (stock.get("prices_per_unit") or {}).get("price")
                if unit_price is None or Decimal(str(unit_price)) * 100 != price:
                    continue
                candidate = {
                    "article": article,
                    "name": name,
                    "packing": packing,
                    "unit_price": unit_price,
                    "price_unit": {
                        "price": str(unit_price),
                        "currency": "RUB",
                        "unit": unit,
                        "text": f"SSR packing.type={unit}; packing.size={size}; prices_per_unit.price={unit_price}",
                    }
                    if size == 1
                    else None,
                }
                if candidate not in matches:
                    matches.append(candidate)
        if len(matches) == 1:
            return matches[0]
    except (ValueError, TypeError, KeyError, InvalidOperation, RecursionError):
        return None
    return None
