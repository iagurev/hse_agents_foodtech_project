import asyncio
from time import monotonic

import httpx
from loguru import logger
from mcp import ClientSession, McpError
from mcp.client.streamable_http import streamablehttp_client
from pydantic import JsonValue, TypeAdapter, ValidationError

from app.catalog.metro_search import CARD_URL, ProductMatch
from app.integrations.metro_mcp import ListSku, public_base, share_url
from app.shopping.metro import METRO_SKU

MATCHES = TypeAdapter(list[ProductMatch])


class MetroMcp:
    """Клиент общего MCP с ограниченным ожиданием и переходом на локальный каталог."""

    def __init__(self, url: str, timeout: float = 4) -> None:
        if not url.endswith("/mcp"):
            raise ValueError("Адрес METRO_MCP_URL должен заканчиваться на /mcp")
        self.base = public_base(url.removesuffix("/mcp"))
        self.url = f"{self.base}/mcp"
        self.timeout = timeout
        self.retry_after = 0.0

    async def call(self, tool: str, arguments: dict[str, JsonValue]) -> dict | None:
        """Выполняет инструмент с ограниченным ожиданием доступности сервиса.

        :param tool: Имя инструмента общего MCP
        :param arguments: Параметры запроса из публичных товарных данных
        :return: Структурированный ответ или None при недоступности
        """
        if monotonic() < self.retry_after:
            return None
        try:
            async with (
                asyncio.timeout(self.timeout),
                streamablehttp_client(self.url, timeout=self.timeout) as (read, write, _),
                ClientSession(read, write) as session,
            ):
                await session.initialize()
                result = await session.call_tool(tool, arguments)
                return None if result.isError else result.structuredContent
        except (McpError, httpx.HTTPError, TimeoutError, ExceptionGroup) as exc:
            self.retry_after = monotonic() + 30
            logger.bind(tool=tool, error_type=type(exc).__name__).warning("METRO MCP temporarily unavailable")
            return None

    async def matches(self, tool: str, arguments: dict[str, JsonValue]) -> list[ProductMatch] | None:
        """Проверяет товарные результаты общего MCP.

        :param tool: Поиск или поиск аналогов
        :param arguments: Текст запроса или артикул
        :return: Карточки METRO, включая пустой результат, либо None при ошибке
        """
        result = await self.call(tool, arguments)
        if result is None:
            return None
        try:
            rows = MATCHES.validate_python(result.get("result"))
        except ValidationError:
            return None
        if len(rows) > 10 or any(
            row.store != "metro"
            or not METRO_SKU.fullmatch(row.sku_id)
            or not CARD_URL.fullmatch(row.source_url or "")
            for row in rows
        ):
            return None
        return rows

    async def build_link(self, quantities: dict[str, float]) -> str | None:
        """Получает публичную ссылку, сверяя адрес и состав списка.

        :param quantities: Публичные артикулы и число упаковок
        :return: Подтверждённая ссылка или None при отказе
        """
        expected = share_url(self.base, quantities)
        if expected is None:
            return None
        items = [
            ListSku(sku_id=sku, packages=int(q)).model_dump(mode="json") for sku, q in quantities.items()
        ]
        result = await self.call("metro_build_list", {"items": items})
        return expected if result and result.get("list_url") == expected else None
