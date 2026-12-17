from functools import partial
from urllib.parse import urlsplit

import httpx

from app.integrations import metro_client
from app.integrations.metro_mcp import create_mcp


async def test_mcp_builds_openable_metro_list_from_search_results() -> None:
    base = "https://metro.example.test"
    server = create_mcp(base)
    app = server.streamable_http_app()
    headers = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-11-25"}
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=base) as client,
    ):
        initialized = await client.post(
            "/mcp",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 0,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "tests", "version": "1"},
                },
            },
        )
        assert initialized.status_code == 200 and "result" in initialized.json()
        search = await client.post(
            "/mcp",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "metro_search_products", "arguments": {"query": "молоко", "limit": 1}},
            },
        )
        product = search.json()["result"]["structuredContent"]["result"][0]
        built = await client.post(
            "/mcp",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "metro_build_list",
                    "arguments": {
                        "items": [
                            {
                                "sku_id": product["sku_id"],
                                "packages": 2,
                            }
                        ]
                    },
                },
            },
        )
        result = built.json()["result"]["structuredContent"]
        assert result["total_is_complete"] and result["subtotal_rub"] == 2 * product["price_rub"]
        link = urlsplit(result["list_url"])
        assert link.netloc == "metro.example.test" and link.path == "/list"
        page = await client.get(result["list_url"])
        assert page.status_code == 200 and product["source_url"] in page.text and "2 уп." in page.text
        assert page.headers["referrer-policy"] == "no-referrer"
        assert (await client.get("/list", params={"items": "bad:0"})).status_code == 400


async def test_shared_mcp_client_searches_and_builds_links(monkeypatch) -> None:
    base = "https://metro.example.test"
    app = create_mcp(base).streamable_http_app()

    def factory(headers, timeout, auth):
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), headers=headers, timeout=timeout, auth=auth
        )

    monkeypatch.setattr(
        metro_client,
        "streamablehttp_client",
        partial(metro_client.streamablehttp_client, httpx_client_factory=factory),
    )
    async with app.router.lifespan_context(app):
        shared = metro_client.MetroMcp(f"{base}/mcp")
        rows = await shared.matches("metro_search_products", {"query": "молоко", "limit": 1})
        assert rows and rows[0].store == "metro"
        assert await shared.build_link({rows[0].sku_id: 2}) == (
            f"{base}/list?items={rows[0].sku_id.removeprefix('metro:')}:2"
        )
