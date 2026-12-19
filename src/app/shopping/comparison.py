import asyncio
from collections import defaultdict
from decimal import Decimal
from typing import Literal

from app.catalog.market_snapshot import load_metro_snapshot
from app.catalog.store import Catalog
from app.models import CartProduct, NormalizedProduct, Number, Product, Record
from app.shopping.calculations import aggregate, purchase_quote

Shop = Literal["vkusvill", "metro"]


class QuotedProduct(Record):
    """Подобранная упаковка и её стоимость для порций рецепта."""

    sku_id: str
    title: str
    url: str | None
    quantity: Number
    sale_unit: Literal["kg", "l"] | None
    package_amount: Number | None
    package_unit: str | None
    price_observed_at: str | None
    conversion_estimated: bool
    cost_rub: Number


class IngredientQuote(Record):
    """Результат подбора одного нормализованного ингредиента в магазине."""

    product_id: str
    name: str
    product: QuotedProduct | None


class StoreQuote(Record):
    """Смета магазина по одному рецепту с явно отмеченным покрытием."""

    store: Shop
    matched: int
    subtotal_rub: Number | None
    items: list[IngredientQuote]


class RecipeComparison(Record):
    """Независимые сметы двух магазинов на одинаковое число порций."""

    recipe_id: str
    title: str
    servings: Number
    stores: list[StoreQuote]


def store_quote(
    store: Shop,
    ingredients: list[CartProduct],
    names: dict[str, NormalizedProduct],
    candidates: dict[str, list[Product]],
) -> StoreQuote:
    """Выбирает вариант с минимальной стоимостью нужного числа упаковок.

    :param store: Магазин, которому принадлежат все кандидаты
    :param ingredients: Количества ингредиентов для выбранных порций
    :param names: Нормализованные продукты и справочные пересчёты единиц
    :param candidates: Подтверждённые соответствия из каталога магазина
    :return: Смета, в которой отсутствие товара видно отдельно от частичной суммы
    """
    items = []
    for ingredient in ingredients:
        normalized = names.get(ingredient.product_id)
        variants = []
        if normalized:
            for sku in candidates.get(ingredient.product_id, []):
                quote = purchase_quote(
                    ingredient.amount,
                    normalized.unit,
                    sku,
                    normalized.conversions.get(sku.package_unit),
                )
                if quote:
                    variants.append((quote["cost_rub"], sku.sku_id, sku, quote["quantity"]))
        selected = None
        if normalized and variants:
            cost, _, sku, quantity = min(variants, key=lambda variant: variant[:2])
            selected = QuotedProduct(
                sku_id=sku.sku_id,
                title=sku.title,
                url=sku.source_url,
                quantity=quantity,
                sale_unit=sku.sale_unit,
                package_amount=sku.package_amount,
                package_unit=sku.package_unit,
                price_observed_at=sku.price_observed_at,
                conversion_estimated=sku.package_unit != normalized.unit,
                cost_rub=cost,
            )
        items.append(
            IngredientQuote(
                product_id=ingredient.product_id,
                name=normalized.name if normalized else ingredient.product_id,
                product=selected,
            )
        )
    costs = [Decimal(str(item.product.cost_rub)) for item in items if item.product is not None]
    return StoreQuote(
        store=store, matched=len(costs), subtotal_rub=float(sum(costs)) if costs else None, items=items
    )


async def compare_recipe(catalog: Catalog, recipe_id: str, servings: float) -> RecipeComparison | None:
    """Сравнивает опубликованные снимки для рецепта без создания корзины.

    :param catalog: Проверенный каталог рецептов и связанных SKU ВкусВилла
    :param recipe_id: Канонический идентификатор рецепта
    :param servings: Число порций, проверенное HTTP-контрактом
    :return: Сравнение или None, если рецепт не найден
    """
    recipe = (await catalog.recipes_by_ids([recipe_id])).get(recipe_id)
    if recipe is None:
        return None
    ingredients = aggregate(
        [
            CartProduct(product_id=item.product_id, amount=item.amount * servings, recipe_ids=[recipe_id])
            for item in recipe.ingredients
        ]
    )
    names = await catalog.products()

    async def vkusvill_candidates(product_id: str) -> list[Product]:
        return await catalog.enrich_skus(await catalog.linked_skus(product_id))

    linked = await asyncio.gather(*(vkusvill_candidates(item.product_id) for item in ingredients))
    vkusvill = {item.product_id: rows for item, rows in zip(ingredients, linked, strict=True)}
    snapshot = load_metro_snapshot()
    metro: dict[str, list[Product]] = defaultdict(list)
    for offer in snapshot.offers:
        metro[offer.product_id].append(offer.as_product(snapshot.observed_at))
    for item in ingredients:
        prepared = await catalog.store_cards(item.product_id, "metro")
        if prepared is not None:
            metro[item.product_id] = [row.priced_product() for row in prepared if row.price_rub is not None]
    return RecipeComparison(
        recipe_id=recipe_id,
        title=recipe.title,
        servings=servings,
        stores=[
            store_quote("vkusvill", ingredients, names, vkusvill),
            store_quote("metro", ingredients, names, metro),
        ],
    )
