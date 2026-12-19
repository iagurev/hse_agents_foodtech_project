import re
from functools import lru_cache

from app.catalog.market_snapshot import load_metro_snapshot
from app.catalog.metro_search import ProductMatch, metro_index, search_metro
from app.models import NormalizedProduct, Product

METRO_SKU = re.compile(r"\bmetro:[0-9]+\b")


@lru_cache(maxsize=1)
def mapped_metro() -> dict[str, list[ProductMatch]]:
    """Индексирует подтверждённые соответствия из небольшого каталога рецептов.

    :return: Товары по ID нормализованного ингредиента
    """
    mapped: dict[str, list[ProductMatch]] = {}
    snapshot = load_metro_snapshot()
    for offer in snapshot.offers:
        card = ProductMatch(
            **offer.as_product(snapshot.observed_at).model_dump(),
            store="metro",
            availability=offer.availability,
        )
        mapped.setdefault(offer.product_id, []).append(card)
    return mapped


def metro_cards(ids: list[str]) -> dict[str, ProductMatch]:
    """Находит карточки METRO по точным идентификаторам.

    :param ids: SKU с префиксом metro:
    :return: Найденные карточки с опубликованными ценами и ссылками
    """
    if not ids:
        return {}
    shared = metro_index().by_sku
    fallback = {card.sku_id: card for cards in mapped_metro().values() for card in cards}
    cards = {}
    for sku_id in ids:
        if not METRO_SKU.fullmatch(sku_id):
            continue
        item = shared.get(sku_id.removeprefix("metro:"))
        if item:
            cards[sku_id] = item.as_match()
        elif sku_id in fallback:
            cards[sku_id] = fallback[sku_id]
    return cards


def metro_candidates(
    product: NormalizedProduct, request: str, remote: list[ProductMatch] | None = None
) -> list[Product]:
    """Собирает варианты METRO для общего выбора и расчёта фасовки.

    :param product: Нормализованный ингредиент
    :param request: Буквальное уточнение пользователя
    :param remote: Ответ общего MCP либо None для локального поиска
    :return: Товары с известной ценой, доступные в снимке
    """
    query = f"{product.name} {request}".strip()
    found = {row.sku_id: row for row in (search_metro(query) if remote is None else remote)}
    if not request:
        for known in mapped_metro().get(product.product_id, []):
            found.setdefault(known.sku_id, known)
    return [
        priced
        for row in found.values()
        if row.availability not in {"OutOfStock", "SoldOut", "Discontinued"}
        and (priced := row.priced_product()) is not None
    ]


def metro_analogs(sku_id: str) -> list[ProductMatch]:
    """Ищет похожие карточки по основным словам исходного товара.

    :param sku_id: SKU исходного товара METRO
    :return: Варианты с близким названием из того же магазина
    """
    source = metro_cards([sku_id]).get(sku_id)
    if source is None:
        raise LookupError("Товар не найден в снимке METRO")
    index = metro_index()
    brand = set(index.tokens(source.brand or ""))
    terms = [token for token in index.tokens(source.title) if token.isalpha() and token not in brand]
    query = " ".join(terms[:2])
    return [card for card in index.search(query, 11) if card.sku_id != sku_id][:10]
