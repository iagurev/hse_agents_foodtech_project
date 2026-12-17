import json
import re
from html.parser import HTMLParser
from typing import Literal

PackageUnit = Literal["g", "ml", "pcs"]
PACKAGE = re.compile(r"(?<!\d)(\d+(?:[.,]\d+)?)\s*(кг|мл|шт\.?|г|л)\s*$", re.I)
MULTIPACK = re.compile(r"\d\s*[xх×*]\s*\d", re.I)
UNITS: dict[str, PackageUnit] = {"кг": "g", "г": "g", "л": "ml", "мл": "ml", "шт": "pcs"}


class ProductMarkup(HTMLParser):
    """Читает Product из JSON-LD без запуска JavaScript.

    Значения внешнего JSON имеют неоднородную структуру и проверяются при использовании.
    """

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] | None = None
        self.products: list[dict] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "script" and dict(attrs).get("type") == "application/ld+json":
            self.parts = []

    def handle_data(self, data: str) -> None:
        if self.parts is not None:
            self.parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag != "script" or self.parts is None:
            return
        source = "".join(self.parts)
        self.parts = None
        try:
            value = json.loads(source)
        except ValueError:
            return
        if isinstance(value, dict) and value.get("@type") == "Product":
            self.products.append(value)


def parse_package(title: str) -> tuple[float, PackageUnit] | None:
    """Извлекает однозначную фасовку из названия карточки.

    :param title: Название из Product
    :return: Количество и единица либо None при неизвестной фасовке
    """
    match = PACKAGE.search(title)
    if not match or MULTIPACK.search(title):
        return None
    count, source_unit = match.groups()
    unit = source_unit.lower().rstrip(".")
    amount = float(count.replace(",", ".")) * (1000 if unit in {"кг", "л"} else 1)
    return (amount, UNITS[unit]) if 0 < amount < float("inf") else None
