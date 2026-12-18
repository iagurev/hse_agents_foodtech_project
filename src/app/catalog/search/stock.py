import math
from dataclasses import dataclass, field

from app.models import NormalizedProduct, Recipe, Record


class Shortage(Record):
    name: str
    amount: float
    unit: str


class Coverage(Record):
    percent: float
    servings: float
    missing: list[Shortage]


@dataclass
class StockSearch:
    """Снимок остатков и расчёты одного поискового запроса."""

    balances: dict[str, float]
    servings: float
    only: bool
    matches: dict[str, Coverage] = field(default_factory=dict, init=False)
    closest: dict[str, Coverage] = field(default_factory=dict, init=False)

    def evaluate(self, recipe: Recipe, products: dict[str, NormalizedProduct]) -> None:
        """Сохраняет покрытие подходящего рецепта.

        :param recipe: Рецепт на базовую порцию
        :param products: Справочник единиц и названий
        """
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
        coverage = Coverage(
            percent=min(99.9, round(100 * ratio, 1)) if missing else 100,
            servings=self.servings,
            missing=[
                Shortage(name=products[pid].name, amount=amount, unit=products[pid].unit)
                for pid, amount in missing.items()
            ],
        )
        if ratio >= 0.8 or math.isclose(ratio, 0.8, rel_tol=1e-12):
            self.matches[recipe.recipe_id] = coverage
        elif ratio > 0:
            self.closest[recipe.recipe_id] = coverage

    def prioritize(self, ranked: list[str]) -> list[str]:
        """Сохраняет порядок релевантности внутри каждой группы.

        :param ranked: ID после поиска
        :return: Полные совпадения и при необходимости близкие
        """
        full = [rid for rid in ranked if not self.matches[rid].missing]
        if len(full) < 3 and not self.only:
            full.extend(rid for rid in ranked if rid in self.matches and self.matches[rid].missing)
        if not full and not self.only:
            full = sorted(
                (rid for rid in ranked if rid in self.closest),
                key=lambda rid: (-self.closest[rid].percent, ranked.index(rid)),
            )
        return full
