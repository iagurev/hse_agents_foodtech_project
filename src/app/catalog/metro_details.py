import re
from html.parser import HTMLParser

from app.catalog.metro_ssr import VERSION, product_packing


class MetroDetails(HTMLParser):
    """Сохраняет состав и единицу именно основной цены карточки, без рекомендаций."""

    def __init__(self) -> None:
        super().__init__()
        self.stack: list[str] = []
        self.active: list[dict] = []
        self.prices: list[dict] = []
        self.composition: str | None = None
        self.categories: list[str] = []
        self.attributes: list[str] = []
        self.script_parts: list[str] | None = None
        self.ssr_script: str = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "script":
            self.script_parts = []
        classes = set((attributes.get("class") or "").split())
        void = tag in {
            "area",
            "base",
            "br",
            "col",
            "embed",
            "hr",
            "img",
            "input",
            "link",
            "meta",
            "source",
            "track",
            "wbr",
        }
        if not void:
            self.stack.append(tag)
        kind = None
        if "style--product-page-major-actual" in classes:
            kind = "price"
        elif classes & {
            "product-page-ingredients",
            "style--product-page-ingredients",
            "product-page-content__ingredients",
        }:
            kind = "composition"
        elif "catalog-breadcrumbs__list-item-link" in classes:
            kind = "category"
        elif "product-attributes__list-item" in classes:
            kind = "attribute"
        if kind:
            self.active.append({"depth": len(self.stack), "kind": kind, "text": []})
        if tag == "meta" and attributes.get("itemprop") in {"price", "priceCurrency"}:
            for block in self.active:
                if block["kind"] == "price":
                    block[attributes["itemprop"]] = attributes.get("content")

    def handle_data(self, data: str) -> None:
        if self.script_parts is not None:
            self.script_parts.append(data)
        for block in self.active:
            block["text"].append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self.script_parts is not None:
            script = "".join(self.script_parts)
            if script.startswith("window.__NUXT__="):
                self.ssr_script = script
            self.script_parts = None
        if tag not in self.stack:
            return
        depth = len(self.stack) - self.stack[::-1].index(tag)
        for block in self.active[:]:
            if block["depth"] < depth:
                continue
            text = " ".join(" ".join(block.pop("text")).split())
            if block["kind"] == "price":
                match = re.search(r"/\s*(кг|л|шт)\b", text)
                self.prices.append(
                    {
                        "price": block.get("price"),
                        "currency": block.get("priceCurrency"),
                        "unit": match[1] if match else None,
                        "text": text,
                    }
                )
            elif block["kind"] == "category":
                if text not in self.categories:
                    self.categories.append(text)
            elif block["kind"] == "attribute":
                if text not in self.attributes:
                    self.attributes.append(text)
            elif self.composition is None:
                self.composition = re.sub(r"^Состав\s*|\s*Полное описание$", "", text).strip() or None
            self.active.remove(block)
        del self.stack[depth - 1 :]

    def facts(self, price: int | None, sku: str | None = None, title: str | None = None) -> dict:
        """Возвращает только единицу цены, совпадающей с JSON-LD в копейках.

        :param price: Проверенная рублёвая цена JSON-LD в копейках
        :param sku: Артикул для сверки с основным товаром SSR
        :param title: Название для сверки с основным товаром SSR
        :return: Состав, единица и исходный фрагмент цены
        """
        from decimal import Decimal, InvalidOperation

        matches = []
        for row in self.prices:
            try:
                if row["currency"] == "RUB" and Decimal(str(row["price"])) * 100 == price and row["unit"]:
                    matches.append(row)
            except InvalidOperation:
                continue
        units = {row["unit"] for row in matches}
        ssr = product_packing(self.ssr_script, sku, title, price) if sku and title else None
        primary = matches[0] if len(units) == 1 else None
        conflict = len(units) > 1
        if not conflict and ssr and ssr["price_unit"]:
            if primary and primary["unit"] != ssr["price_unit"]["unit"]:
                primary = None
                conflict = True
            elif primary is None:
                primary = ssr["price_unit"]
        return {
            "composition": self.composition,
            "price_unit": primary,
            "categories": self.categories,
            "attributes": self.attributes,
            "ssr_product": ssr,
            "ssr_version": VERSION,
            "quantity_conflict": conflict,
        }
