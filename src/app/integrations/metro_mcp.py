import asyncio
import os
from html import escape
from typing import Annotated
from urllib.parse import urlsplit

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import Field, ValidationError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse

from app.catalog.metro_search import ProductMatch, search_metro
from app.models import CartLimits, Number, Record
from app.shopping.calculations import cart_total
from app.shopping.metro import metro_analogs, metro_cards

MAX_ITEMS = 100
LOCAL_URL = "http://127.0.0.1:8082"


class ListSku(Record):
    """Количество упаковок конкретного товара METRO."""

    sku_id: str = Field(pattern=r"^metro:[0-9]{1,9}$")
    packages: int = Field(strict=True, ge=1, le=999)


class ListItem(Record):
    """Товар и количество в готовом списке."""

    product: ProductMatch
    packages: int


class MetroList(Record):
    """Результат подбора со ссылкой на список и известной суммой."""

    items: list[ListItem]
    missing: list[str]
    subtotal_rub: Number | None
    total_is_complete: bool
    list_url: str | None


def public_base(url: str) -> str:
    """Проверяет публичный адрес, который попадёт в ссылки MCP.

    :param url: Публичный HTTP-адрес. HTTP допустим для localhost.
    :return: Адрес без завершающего слеша
    """
    parsed = urlsplit(url)
    if (
        not parsed.hostname
        or parsed.username is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or (
            parsed.scheme != "https"
            and (parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1", "::1"})
        )
    ):
        raise ValueError("Укажите корневой HTTPS-адрес MCP или HTTP для localhost")
    return url.rstrip("/")


def share_url(base: str, quantities: dict[str, float]) -> str | None:
    """Формирует переносимую ссылку из публичных артикулов и целых количеств.

    :param base: Публичный адрес сервиса списков
    :param quantities: Количество упаковок по SKU
    :return: Ссылка или None для пустого либо слишком большого списка
    """
    if not 1 <= len(quantities) <= MAX_ITEMS:
        return None
    try:
        items = [ListSku(sku_id=sku, packages=int(q)) for sku, q in quantities.items() if q == int(q)]
    except (ValidationError, ValueError, OverflowError):
        return None
    if len(items) != len(quantities):
        return None
    encoded = ",".join(f"{row.sku_id.removeprefix('metro:')}:{row.packages}" for row in items)
    return f"{public_base(base)}/list?items={encoded}"


def build_list(items: list[ListSku], base: str) -> MetroList:
    """Собирает список без обращения к магазину и сохраняет неизвестную цену.

    :param items: Подобранные товары и целое число упаковок
    :param base: Публичный адрес сервиса списков
    :return: Товары, пропуски, сумма из снимка и ссылка на страницу
    """
    quantities: dict[str, float] = {}
    for row in items:
        quantities[row.sku_id] = quantities.get(row.sku_id, 0) + row.packages
    cards = metro_cards(list(quantities))
    prices = {sku: card.price_rub for sku, card in cards.items() if card.price_rub is not None}
    subtotal, _ = cart_total(quantities, prices, CartLimits(budget_rub=None))
    return MetroList(
        items=[
            ListItem(product=cards[sku], packages=int(q)) for sku, q in quantities.items() if sku in cards
        ],
        missing=[sku for sku in quantities if sku not in cards],
        subtotal_rub=subtotal,
        total_is_complete=len(prices) == len(quantities) and subtotal is not None,
        list_url=share_url(base, quantities),
    )


def render_list(result: MetroList) -> str:
    """Рисует открытую по ссылке страницу со ссылками на товары и упаковками.

    :param result: Список, рассчитанный по общему снимку
    :return: Страница без скриптов и сторонних ресурсов
    """
    rows = []
    for item in result.items:
        product = item.product
        price = (
            f"{product.price_rub:.2f} ₽ за упаковку" if product.price_rub is not None else "Цена неизвестна"
        )
        count = f"{item.packages} уп. · {price}"
        link = escape(product.source_url or "", quote=True)
        name = escape(product.title)
        rows.append(f'<li><a href="{link}" rel="noreferrer">{name}</a><p>{escape(count)}</p></li>')
    for sku in result.missing:
        rows.append(f"<li>Товар {escape(sku.removeprefix('metro:'))} не найден в снимке</li>")
    total = "Цена неизвестна" if result.subtotal_rub is None else f"{result.subtotal_rub:.2f} ₽"
    label = "Итого по снимку" if result.total_is_complete else "Известная стоимость"
    return (
        '<!doctype html><html lang="ru"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>Покупки METRO · К столу</title>"
        "<style>body{font:1rem/1.5 system-ui;max-width:42rem;margin:2rem auto;padding:0 1.25rem;color:#1b2926}"
        "li{margin:1rem 0}li p{margin:0;color:#425650}a{color:#145c4e}</style>"
        f"<main><h1>Покупки METRO</h1><p>{label} · <strong>{total}</strong></p><ol>{''.join(rows)}</ol>"
        "<p>Цены из снимка каталога. Наличие проверяйте на карточке товара.</p></main></html>"
    )


def create_mcp(base: str = LOCAL_URL) -> FastMCP:
    """Поднимает MCP и публичные страницы готовых списков на одном адресе.

    :param base: Публичный адрес, включаемый в ссылки
    :return: MCP с транспортом Streamable HTTP
    """
    base = public_base(base)
    host = urlsplit(base).netloc
    server = FastMCP(
        "METRO · К столу",
        instructions="Поиск и списки покупок по снимку каталога METRO. Списки содержат ссылки на карточки.",
        stateless_http=True,
        json_response=True,
        max_request_body_size=32 * 1024,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[host, "127.0.0.1:*", "localhost:*"],
            allowed_origins=[base],
        ),
    )
    read_only = ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
    )

    @server.tool(annotations=read_only)
    async def metro_search_products(
        query: Annotated[str, Field(min_length=1, max_length=160)],
        limit: Annotated[int, Field(ge=1, le=10)] = 10,
    ) -> list[ProductMatch]:
        """Находит товары METRO по названию, свойствам или артикулу."""
        return await asyncio.to_thread(search_metro, query.strip(), limit)

    @server.tool(annotations=read_only)
    async def metro_product_analogs(
        sku_id: Annotated[str, Field(pattern=r"^metro:[0-9]{1,9}$")],
    ) -> list[ProductMatch]:
        """Находит похожие карточки METRO по артикулу исходного товара."""
        return await asyncio.to_thread(metro_analogs, sku_id)

    @server.tool(annotations=read_only)
    async def metro_build_list(
        items: Annotated[list[ListSku], Field(min_length=1, max_length=MAX_ITEMS)],
    ) -> MetroList:
        """Считает упаковки и сумму по снимку и даёт ссылку на готовый список покупок."""
        return await asyncio.to_thread(build_list, items, base)

    @server.custom_route("/list", methods=["GET"])
    async def open_list(request: Request) -> HTMLResponse:
        """Показывает переносимый список из артикулов и количества упаковок."""
        encoded = request.query_params.get("items", "")
        parts = encoded.split(",")
        try:
            if not encoded or len(encoded) > 1600 or len(parts) > MAX_ITEMS:
                raise ValueError
            items = [
                ListSku(sku_id=f"metro:{sku}", packages=int(qty))
                for sku, qty in (part.split(":", 1) for part in parts)
            ]
        except ValueError:
            return HTMLResponse("Некорректная ссылка на список METRO", status_code=400)
        result = await asyncio.to_thread(build_list, items, base)
        return HTMLResponse(
            render_list(result),
            headers={
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'",
            },
        )

    @server.custom_route("/health", methods=["GET"])
    async def health(_: Request) -> JSONResponse:
        """Подтверждает готовность HTTP-сервиса."""
        return JSONResponse({"status": "ok"})

    return server


def create_app() -> Starlette:
    """Создаёт ASGI-приложение с указанным публичным адресом.

    :return: HTTP-приложение MCP
    """
    return create_mcp(os.getenv("METRO_MCP_PUBLIC_URL", LOCAL_URL)).streamable_http_app()
