import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import httpx

from scripts import import_metro_assortment as importer

XMLNS = "http://www.sitemaps.org/schemas/sitemap/0.9"
ORIGIN = importer.ORIGIN


def product(sku: str, title: str, price: str | None, availability: str) -> str:
    data = {
        "@type": "Product",
        "name": title,
        "sku": sku,
        "brand": {"name": "METRO Chef"},
        "offers": {
            "price": price,
            "priceCurrency": "RUB",
            "availability": f"https://schema.org/{availability}",
        },
    }
    return f'<script type="application/ld+json">{json.dumps(data, ensure_ascii=False)}</script>'


def test_full_assortment_deduplication_nullable_fields_and_resume(tmp_path: Path, monkeypatch) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        requests.append(path)
        if path == "/robots.txt":
            return httpx.Response(
                200, text=f"User-agent: *\nDisallow: /products/*-blocked\nSitemap: {ORIGIN}/sitemap.xml"
            )
        if path == "/sitemap.xml":
            return httpx.Response(
                200,
                text=f'<sitemapindex xmlns="{XMLNS}"><sitemap><loc>{ORIGIN}/sitemap-1.xml</loc>'
                f"</sitemap><sitemap><loc>{ORIGIN}/sitemap-2.xml</loc></sitemap></sitemapindex>",
            )
        if path in {"/sitemap-1.xml", "/sitemap-2.xml"}:
            if invalid_map and path == "/sitemap-2.xml":
                return httpx.Response(200, text="<broken")
            ids = ["a", "b", "c"] if path.endswith("1.xml") else ["a", "d-blocked", "e", "f"]
            return httpx.Response(
                200,
                text=f'<urlset xmlns="{XMLNS}">'
                + "".join(f"<url><loc>{ORIGIN}/products/{item}</loc></url>" for item in ids)
                + f"<url><loc>{ORIGIN}/category/tea</loc></url></urlset>",
            )
        if path == "/products/a":
            return httpx.Response(200, text=product("42", "Соль, 1 кг", "12.34", "InStock"))
        if path == "/products/b":
            return httpx.Response(200, text=product("43", "Товар без фасовки", None, "OutOfStock"))
        if path == "/products/c":
            return httpx.Response(301, headers={"Location": "/products/a"})
        if path == "/products/e":
            return httpx.Response(404)
        if path == "/products/f" and not rate_limited:
            return httpx.Response(200, text="<html>Публичная карточка без JSON-LD</html>")
        if path == "/products/f":
            return httpx.Response(429, headers={"Retry-After": "7200"})
        raise AssertionError(path)

    requests: list[str] = []
    rate_limited = True
    invalid_map = False
    real_client = httpx.Client
    monkeypatch.setattr(importer.time, "sleep", lambda _: None)
    monkeypatch.setattr(
        importer.httpx,
        "Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handle), **kwargs),
    )
    path = tmp_path / "metro.sqlite"
    with sqlite3.connect(path) as db:
        db.executescript(importer.SCHEMA)
        assert importer.run_network_command(db, "discover", None, path) == 0
        assert importer.status(db)["states"] == {"pending": 6}
        assert importer.run_network_command(db, "collect", 2, path) == 0
        assert importer.run_network_command(db, "collect", None, path) == 2
        assert importer.status(db)["states"] == {
            "imported": 3,
            "missing": 1,
            "pending": 1,
            "robots_blocked": 1,
        }
        before = len(requests)
        assert importer.run_network_command(db, "collect", None, path) == 2
        assert len(requests) == before
        assert "/products/d-blocked" not in requests
        assert requests.count("/products/b") == 1
        assert db.execute(
            "SELECT sku, price_kopecks, availability, package_amount, package_unit FROM assortment ORDER BY sku"
        ).fetchall() == [
            ("42", 1234, "InStock", 1000.0, "g"),
            ("43", None, "OutOfStock", None, None),
        ]

        rate_limited = False
        with db:
            db.execute("UPDATE metadata SET value = '2000-01-01T00:00:00+00:00' WHERE key = 'cooldown_until'")
        assert importer.run_network_command(db, "collect", None, path) == 0
        assert requests[before:] == ["/robots.txt", "/products/f"]
        report = importer.status(db)
        assert report["states"].get("unparsed") == 1
        assert "pending" not in report["states"] and "cooldown_until" not in report

        invalid_map = True
        assert importer.run_network_command(db, "discover", None, path) == 2
        assert importer.status(db) == report


def test_sample_stops_at_unique_product_target_and_resumes(tmp_path: Path) -> None:
    def card(url: str) -> dict:
        requested.append(url)
        name = url.rsplit("/", 1)[-1]
        sku = "existing" if name.startswith("duplicate") else name
        return {"state": "imported", "sku": sku, "title": name}

    requested: list[str] = []
    path = tmp_path / "metro.sqlite"
    with sqlite3.connect(path) as db:
        db.executescript(importer.SCHEMA)
        importer.save_discovery(
            db,
            {
                f"{ORIGIN}/products/{name}": None
                for name in (
                    "apple",
                    "cheese",
                    "coffee",
                    "duplicate-1",
                    "duplicate-2",
                    "existing",
                    "pasta",
                    "shampoo",
                    "water",
                )
            },
        )
        db.execute(
            "UPDATE cards SET state = 'imported', sku = 'existing' WHERE url = ?",
            (f"{ORIGIN}/products/existing",),
        )
        site = SimpleNamespace(card=card)
        importer.collect(db, site, limit=1, target_products=3)
        assert len(requested) == 1
        importer.collect(db, site, limit=None, target_products=3)
        assert db.execute("SELECT count(*) FROM assortment").fetchone()[0] == 3
        assert len(requested) == len(set(requested))
        assert f"{ORIGIN}/products/existing" not in requested
        assert importer.status(db)["states"]["pending"] > 0
        before = list(requested)
        importer.collect(db, site, limit=None, target_products=3)
        assert requested == before


def test_sample_continues_after_isolated_card_failure(tmp_path: Path) -> None:
    def card(url: str) -> dict:
        if not requested:
            requested.append(url)
            raise importer.CardUnavailable("HTTP 502")
        requested.append(url)
        return {"state": "imported", "sku": "42", "title": "Соль, 1 кг"}

    requested: list[str] = []
    with sqlite3.connect(tmp_path / "metro.sqlite") as db:
        db.executescript(importer.SCHEMA)
        importer.save_discovery(
            db, {f"{ORIGIN}/products/a": None, f"{ORIGIN}/products/b": None, f"{ORIGIN}/products/c": None}
        )
        importer.collect(db, SimpleNamespace(card=card), limit=None, target_products=1)
        assert importer.status(db)["states"] == {"imported": 1, "pending": 1, "unparsed": 1}
        assert db.execute("SELECT reason FROM cards WHERE url = ?", (requested[0],)).fetchone() == (
            "temporary_card_failure: HTTP 502",
        )
