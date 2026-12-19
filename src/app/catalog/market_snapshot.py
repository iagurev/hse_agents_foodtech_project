from datetime import datetime
from functools import lru_cache
from importlib.resources import files
from typing import Literal

from pydantic import AwareDatetime, Field, model_validator

from app.catalog.metro_search import CARD_URL
from app.models import Number, Product, Record

METRO_PRODUCT_URL = CARD_URL


class MetroOffer(Record):
    """Публичное предложение METRO, сопоставленное с ингредиентом каталога."""

    product_id: str = Field(min_length=1)
    sku: str = Field(pattern=r"^[0-9]+$")
    title: str = Field(min_length=1)
    price_rub: Number = Field(gt=0)
    package_amount: Number = Field(gt=0)
    package_unit: Literal["g", "ml", "pcs"]
    source_url: str = Field(pattern=METRO_PRODUCT_URL)
    availability: str | None = None
    observed_at: AwareDatetime | None = None
    package_basis: str | None = None
    sale_unit: Literal["kg", "l"] | None = None
    composition: str | None = None

    def as_product(self, observed_at: datetime) -> Product:
        """Возвращает карточку для общего расчёта количества и стоимости.

        :param observed_at: Время получения цены
        :return: Товар полностью в пространстве идентификаторов METRO
        """
        return Product(
            sku_id=f"metro:{self.sku}",
            title=self.title,
            price_rub=self.price_rub,
            package_amount=self.package_amount,
            package_unit=self.package_unit,
            source_url=self.source_url,
            package_basis=self.package_basis or "Название товара в каталоге METRO",
            price_source="Снимок каталога METRO",
            price_observed_at=(self.observed_at or observed_at).isoformat(),
            sale_unit=self.sale_unit,
            composition=self.composition,
        )


class MetroSnapshot(Record):
    """Компактный срез публичного каталога на дату импорта."""

    store: Literal["metro"] = "metro"
    observed_at: AwareDatetime
    offers: list[MetroOffer] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_skus(self) -> "MetroSnapshot":
        """Отклоняет повтор артикула магазина, в том числе с разными связями."""
        if len({offer.sku for offer in self.offers}) != len(self.offers):
            raise ValueError("Повторяющийся SKU в снимке METRO")
        if len({offer.source_url for offer in self.offers}) != len(self.offers):
            raise ValueError("Повторяющаяся ссылка в снимке METRO")
        return self


@lru_cache(maxsize=1)
def load_metro_snapshot() -> MetroSnapshot:
    """Читает проверяемый снимок из ресурсов приложения.

    :return: Снимок METRO с привязками к нормализованным продуктам
    """
    return MetroSnapshot.model_validate_json(
        files("app.catalog").joinpath("metro_snapshot.json").read_bytes()
    )
