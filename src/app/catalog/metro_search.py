import gzip
import re
from functools import lru_cache
from importlib.resources import files
from typing import Literal

from pydantic import Field, TypeAdapter

from app.catalog.search.features import Language
from app.models import Number, Product, Record, StoreName

SNAPSHOT = "metro_search.json.gz"
TOKEN = re.compile(r"[a-zа-яё]+|\d+(?:[.,]\d+)?", re.I)
CARD_URL = re.compile(
    r"https://online\.metro-cc\.ru/products/(?!\.{1,2}\Z)(?:[A-Za-z0-9._~-]|%[89A-Fa-f][0-9A-Fa-f])+\Z"
)


class ProductMatch(Product):
    """Результат поиска, в котором явно указаны магазин и доступные данные."""

    price_rub: Number | None = Field(description="Наблюдавшаяся цена в рублях либо null без цены")
    store: StoreName = Field(description="Магазин, опубликовавший карточку товара")
    brand: str | None = Field(default=None, description="Бренд в карточке, если он указан")
    availability: str | None = Field(default=None, description="Наличие на момент снимка магазина")

    def priced_product(self) -> Product | None:
        """Передаёт товар с известной ценой в общий расчёт упаковок.

        :return: Карточка для расчёта либо None при неизвестной цене
        """
        if self.price_rub is None:
            return None
        return Product.model_validate(self.model_dump(include=set(Product.model_fields)))


class MetroSearchItem(Record):
    """Публичные поля карточки METRO для общего снимка команды."""

    sku: str = Field(pattern=r"^[0-9]+$")
    title: str = Field(min_length=1)
    brand: str | None
    price_kopecks: int | None = Field(ge=1)
    availability: str | None
    package_amount: Number | None
    package_unit: Literal["g", "ml", "pcs"] | None
    source_url: str = Field(pattern=CARD_URL)
    observed_at: str
    category: Literal["food", "nonfood", "pet", "alcohol", "unknown"] = "food"
    product_id: str | None = None
    label_status: str | None = None
    search_terms: list[str] = Field(default_factory=list)
    package_basis: str | None = None
    sale_unit: Literal["kg", "l"] | None = None
    composition: str | None = None

    def as_match(self) -> ProductMatch:
        """Передаёт карточку агенту, сохраняя неизвестную цену и источник.

        :return: Найденный товар METRO
        """
        return ProductMatch(
            sku_id=f"metro:{self.sku}",
            title=self.title,
            price_rub=self.price_kopecks / 100 if self.price_kopecks is not None else None,
            package_amount=self.package_amount,
            package_unit=self.package_unit,
            package_basis=self.package_basis
            or ("Название карточки METRO" if self.package_amount is not None else None),
            source_url=self.source_url,
            price_source="Снимок каталога METRO",
            price_observed_at=self.observed_at if self.price_kopecks is not None else None,
            store="metro",
            brand=self.brand,
            availability=self.availability,
            sale_unit=self.sale_unit,
            composition=self.composition,
        )


ITEMS = TypeAdapter(list[MetroSearchItem])


class MetroSearch:
    """Ищет по словам русского названия, бренду и артикулу опубликованных карточек."""

    def __init__(self, items: list[MetroSearchItem]) -> None:
        self.language = Language()
        self.by_sku = {item.sku: item for item in items}
        self.index = []
        for item in items:
            title = self.tokens(item.title)
            aliases = self.tokens(" ".join(item.search_terms))
            self.index.append(
                (item, " ".join(title), frozenset([*title, *aliases, *self.tokens(item.brand or "")]))
            )

    def tokens(self, value: str) -> list[str]:
        """Нормализует слова и сохраняет числовые свойства товара.

        :param value: Строка из запроса, названия или бренда
        :return: Список нормализованных слов и чисел
        """
        return [
            self.language.lemma(token) if token.isalpha() else token.replace(",", ".")
            for token in TOKEN.findall(value.lower())
        ]

    def search(self, query: str, limit: int = 10) -> list[ProductMatch]:
        """Возвращает точный артикул или карточки, содержащие все слова запроса.

        :param query: Артикул, название и обязательные свойства товара
        :param limit: Максимальное число результатов
        :return: Подходящие карточки в порядке релевантности
        """
        sku = query.strip().lower().removeprefix("metro:")
        if sku in self.by_sku:
            return [self.by_sku[sku].as_match()]
        tokens = self.tokens(query)
        if not tokens:
            return []
        terms = set(tokens)
        phrase = f" {' '.join(tokens)} "
        matches = [
            (item, f" {title} ".find(phrase), len(title))
            for item, title, words in self.index
            if item.category == "food" and terms <= words
        ]
        matches.sort(
            key=lambda row: (
                row[1] == -1,
                row[1],
                row[0].availability != "InStock",
                row[2],
                row[0].sku,
            )
        )
        return [item.as_match() for item, _, _ in matches[:limit]]


@lru_cache(maxsize=1)
def metro_index() -> MetroSearch:
    """Строит локальный индекс общего каталога при первом поиске.

    :return: Индекс из ресурсов Python-пакета без обращения к магазину
    """
    source = files("app.catalog").joinpath(SNAPSHOT)
    return MetroSearch(ITEMS.validate_json(gzip.decompress(source.read_bytes())))


def search_metro(query: str, limit: int = 10) -> list[ProductMatch]:
    """Выполняет поиск по каталогу METRO из поставки приложения.

    :param query: Название, свойства либо артикул
    :param limit: Максимальное число результатов
    :return: Карточки METRO
    """
    return metro_index().search(query, limit)
