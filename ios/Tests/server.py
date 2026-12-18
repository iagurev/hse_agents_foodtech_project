import asyncio
import socket
import sys
from pathlib import Path
from types import SimpleNamespace

import uvicorn
from fastapi import Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from app.catalog.store import Catalog
from app.config import Config
from app.shopping.service import Shopper
from app.web.inventory_photo import Detection, PhotoResult
from app.web.server import create_app
from app.web.storage import WebStore
from tests.test_web_app import Guard, Harness, Products


class PhotoAgent:
    async def run(self, prompt: list) -> SimpleNamespace:
        directory, photo = prompt
        assert photo.data.startswith(b"\xff\xd8")
        key = next(line.split("\t")[0] for line in directory.splitlines() if line.endswith("\tg"))
        item = Detection(name="Продукт", product_id=key, amount=250)
        return SimpleNamespace(output=PhotoResult(items=[item]))


def serve(directory: Path) -> None:
    """Запускает изолированный сервер с тестовыми ответами вместо внешних вызовов.

    :param directory: Временный каталог проверки
    """
    config = Config(
        _env_file=None,
        database_path=directory / "smoke.sqlite",
        openrouter_api_key=None,
        langfuse_enabled=False,
    )
    store = WebStore(config.database_path)
    catalog = Catalog(
        config.recipes_database_path, config.products_database_path, config.sources_database_path
    )
    harness = Harness(store, Shopper(store, catalog, Products(), None))
    harness.wait = asyncio.Event()
    app = create_app(config, store=store, catalog=catalog, session=harness, guard=Guard())
    first = True

    @app.middleware("http")
    async def fixtures(request: Request, call_next):
        nonlocal first
        path = request.url.path
        if path == "/api/inventory/recognize":
            if request.headers.get("content-type") != "image/jpeg":
                return Response(status_code=415)
            app.state.photo_agent = PhotoAgent()
        if path == "/api/me" and first:
            first = False
            return JSONResponse({"detail": "Сервер временно недоступен"}, status_code=503)
        if path == "/api/test/finish":
            harness.wait.set()
            return JSONResponse({"ok": True})
        if path == "/api/test/redirect":
            return RedirectResponse("/api/health")
        if path.endswith("/image"):
            return Response(status_code=404)
        return await call_next(request)

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        (directory / "port").write_text(str(sock.getsockname()[1]))
        uvicorn.Server(uvicorn.Config(app, log_level="warning")).run(sockets=[sock])


if __name__ == "__main__":
    serve(Path(sys.argv[1]))
