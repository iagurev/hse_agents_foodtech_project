import math
from dataclasses import dataclass, field
from typing import Literal

from pydantic import Field

from app.models import NormalizedProduct, Recipe, Record


class Shortage(Record):
    name: str = Field(description="Продукт, которого не хватает для приготовления")
    amount: float = Field(description="Сколько нужно докупить на все указанные порции")
    unit: str = Field(description="Единица недостающего количества из справочника продуктов")


class Coverage(Record):
    inventory_mode: Literal["prefer", "only"] = Field(
        default="prefer", description="prefer допускает докупку, only требует полного покрытия запасами"
    )
    percent: float = Field(description="Средний процент обеспеченности ингредиентов домашними запасами")
    servings: float = Field(description="Число базовых порций, для которых проверены запасы")
    missing: list[Shortage] = Field(description="Недостающие продукты, пустой список при полном покрытии")


@dataclass
class StockSearch:
    """Снимок остатков и расчёты одного поискового запроса."""

    balances: dict[str, float]
    servings: float
    only: bool
    excluded: frozenset[str] = frozenset()
    matches: dict[str, Coverage] = field(default_factory=dict, init=False)

    def evaluate(self, recipe: Recipe, products: dict[str, NormalizedProduct]) -> None:
        """Сохраняет покрытие подходящего рецепта.

        :param recipe: Рецепт на базовую порцию
        :param products: Справочник единиц и названий
        """
        if recipe.recipe_id in self.excluded:
            return
        amounts: dict[str, float] = {}
        for item in recipe.ingredients:
            amounts[item.product_id] = amounts.get(item.product_id, 0) + item.amount
        if not amounts:
            return
        missing = {}
        fractions = []
        for pid, amount in amounts.items():
            required = amount * self.servings
            if required <= 0 or not math.isfinite(required):
                return
            available = self.balances.get(pid, 0)
            if available < required and not math.isclose(available, required, rel_tol=1e-12):
                if self.only:
                    return
                missing[pid] = required - available
            fractions.append(min(1, available / required))
        ratio = math.fsum(fractions) / len(amounts)
        if ratio < 0.8 and not math.isclose(ratio, 0.8, rel_tol=1e-12):
            return
        self.matches[recipe.recipe_id] = Coverage(
            inventory_mode="only" if self.only else "prefer",
            percent=min(99.9, round(100 * ratio, 1)) if missing else 100,
            servings=self.servings,
            missing=[
                Shortage(name=products[pid].name, amount=amount, unit=products[pid].unit)
                for pid, amount in missing.items()
            ],
        )

    def prioritize(self, ranked: list[str]) -> list[str]:
        """Сохраняет порядок релевантности внутри каждой группы.

        :param ranked: ID после поиска
        :return: Полные совпадения и при необходимости близкие
        """
        full = [rid for rid in ranked if not self.matches[rid].missing]
        if len(full) < 3 and not self.only:
            full.extend(rid for rid in ranked if self.matches[rid].missing)
        return full
