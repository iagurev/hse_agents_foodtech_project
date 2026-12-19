import argparse
import json
import re
import sqlite3
import sys
import time
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal, DecimalException
from email.utils import parsedate_to_datetime
from hashlib import sha256
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx
from loguru import logger

from app.catalog.metro_cards import ProductMarkup, parse_package
from app.catalog.metro_details import MetroDetails

ORIGIN = "https://online.metro-cc.ru"
USER_AGENT = "HSE-Foodtech-Catalog/1.0"
DEFAULT_DB = Path(__file__).resolve().parents[2] / "hse_agents_runtime/metro_assortment.sqlite"
SITEMAP_URL = re.compile(r"https://online\.metro-cc\.ru/sitemap(?:-\d+)?\.xml\Z")
PRODUCT_URL = re.compile(
    r"https://online\.metro-cc\.ru/products/(?!\.{1,2}\Z)(?:[A-Za-z0-9._~-]|%[89A-Fa-f][0-9A-Fa-f])+\Z"
)
AVAILABILITY = re.compile(r"https?://schema\.org/([A-Za-z]+)\Z")
MIN_INTERVAL = 1.0
MAX_DOCUMENT = 24 * 1024 * 1024
MAX_CARD = 3 * 1024 * 1024
TARGET_PRODUCTS = 5_000
SAMPLE_VERSION = b"metro-assortment-v1:"
SCHEMA = """
CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS cards (
    url TEXT PRIMARY KEY,
    lastmod TEXT,
    current INTEGER NOT NULL DEFAULT 1,
    state TEXT NOT NULL DEFAULT 'pending'
        CHECK (state IN ('pending', 'imported', 'missing', 'unparsed', 'robots_blocked')),
    resolved_url TEXT,
    observed_at TEXT,
    status_code INTEGER,
    reason TEXT,
    sku TEXT,
    title TEXT,
    brand TEXT,
    price_kopecks INTEGER,
    availability TEXT,
    package_amount REAL,
    package_unit TEXT
);
CREATE INDEX IF NOT EXISTS cards_queue ON cards(url) WHERE current = 1 AND state = 'pending';
CREATE TABLE IF NOT EXISTS sample_queue (sort_key BLOB NOT NULL, url TEXT PRIMARY KEY);
CREATE INDEX IF NOT EXISTS sample_order ON sample_queue(sort_key, url);
CREATE VIEW IF NOT EXISTS assortment AS
SELECT sku, title, brand, price_kopecks, availability, package_amount, package_unit,
       coalesce(resolved_url, url) AS source_url, observed_at
FROM (
    SELECT *, row_number() OVER (
        PARTITION BY coalesce(sku, url) ORDER BY observed_at DESC, url ASC
    ) AS rank
    FROM cards WHERE current = 1 AND state = 'imported'
) WHERE rank = 1;
"""


class Paused(RuntimeError):
    """Запросы остановлены до окончания паузы или ручной проверки ответа."""

    def __init__(self, reason: str, until: datetime | None) -> None:
        super().__init__(reason)
        self.until = until


class CardUnavailable(RuntimeError):
    """Временный сбой отдельной карточки без указания о паузе от сайта."""


def retry_until(value: str | None, minimum_seconds: int) -> datetime:
    """Выбирает более поздний срок из паузы клиента и Retry-After сервера.

    :param value: Заголовок Retry-After
    :param minimum_seconds: Минимальная пауза клиента в секундах
    :return: Время следующей допустимой попытки
    """
    now = datetime.now(UTC)
    fallback = now + timedelta(seconds=minimum_seconds)
    if not value:
        return fallback
    try:
        if value.isascii() and value.isdigit():
            return max(fallback, now + timedelta(seconds=int(value)))
        parsed = parsedate_to_datetime(value)
        return max(fallback, parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed)
    except (ValueError, OverflowError):
        return fallback


class MetroSite:
    """Читает карту сайта и опубликованные карточки с одним HTTP-запросом за раз."""

    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self.next_request = 0.0
        self.interval = MIN_INTERVAL
        self.robots = RobotFileParser(f"{ORIGIN}/robots.txt")
        with self.request(self.robots.url) as response:
            response.raise_for_status()
            rules = self.read_document(response, limit=256 * 1024).decode("utf-8-sig").splitlines()
        self.robots.parse(rules)
        # robotparser в Python 3.12 проверяет префиксы. Учитываем также шаблоны
        # запрета сайта для путей, которые импортёр может запросить.
        self.patterns = [
            re.compile(
                re.escape(rule.removesuffix("$")).replace(r"\*", ".*") + ("$" if rule.endswith("$") else "")
            )
            for line in rules
            if (rule := line.partition("#")[0].partition(":")[2].strip())
            and line.partition(":")[0].strip().lower() == "disallow"
            and any(char in rule for char in "*$")
        ]
        if rate := self.robots.request_rate(USER_AGENT):
            self.interval = max(self.interval, rate.seconds / max(1, rate.requests))
        self.interval = max(self.interval, self.robots.crawl_delay(USER_AGENT) or 0)
        self.next_request = max(self.next_request, time.monotonic() + self.interval)

    def allowed(self, url: str) -> bool:
        """Проверяет разрешение на чтение точного публичного пути.

        :param url: Проверенный URL ресурса METRO
        :return: Разрешён ли запрос
        """
        return self.robots.can_fetch(USER_AGENT, url) and not any(
            rule.search(urlsplit(url).path) for rule in self.patterns
        )

    @contextmanager
    def request(self, url: str) -> Iterator[httpx.Response]:
        """Выполняет публичный GET и останавливается при ограничении сервера.

        :param url: Адрес ресурса METRO
        :return: Открытый поток ответа
        """
        time.sleep(max(0.0, self.next_request - time.monotonic()))
        self.next_request = time.monotonic() + self.interval
        is_card = PRODUCT_URL.fullmatch(url) is not None
        try:
            with self.client.stream("GET", url) as response:
                status = response.status_code
                retry_after = response.headers.get("Retry-After")
                if status in {401, 403, 451}:
                    raise Paused(f"HTTP {status}", None)
                if is_card and status in {502, 504} and retry_after is None:
                    raise CardUnavailable(f"HTTP {status}")
                if status in {408, 429} or status >= 500:
                    minimum = 3600 if status == 429 else 900
                    raise Paused(f"HTTP {status}", retry_until(retry_after, minimum))
                yield response
        except httpx.ReadTimeout as exc:
            if is_card:
                raise CardUnavailable(type(exc).__name__) from exc
            raise Paused(type(exc).__name__, retry_until(None, 900)) from exc
        except httpx.ConnectTimeout as exc:
            raise Paused(type(exc).__name__, retry_until(None, 60)) from exc
        except httpx.RequestError as exc:
            raise Paused(type(exc).__name__, retry_until(None, 900)) from exc

    @staticmethod
    def read_document(response: httpx.Response, limit: int = MAX_DOCUMENT) -> bytes:
        """Читает документ с ограничением на размер распакованного ответа.

        :param response: Открытый поток
        :param limit: Максимальный размер результата
        :return: Байты документа
        """
        body = bytearray()
        for chunk in response.iter_bytes(chunk_size=65536):
            if len(body) + len(chunk) > limit:
                raise ValueError("Документ METRO превышает допустимый размер")
            body.extend(chunk)
        return bytes(body)

    def discover(self) -> dict[str, str | None]:
        """Собирает все уникальные ссылки на карточки из объявленных карт.

        :return: Точные URL и даты изменения из карт, если они опубликованы
        """
        maps = list(self.robots.site_maps() or [])
        if not maps:
            raise ValueError("В robots.txt нет карты сайта")
        seen: set[str] = set()
        urls: dict[str, str | None] = {}
        while maps:
            sitemap = maps.pop(0)
            if sitemap in seen:
                continue
            if not SITEMAP_URL.fullmatch(sitemap) or not self.allowed(sitemap) or len(seen) >= 50:
                raise ValueError(f"Не удалось подтвердить карту METRO: {sitemap}")
            with self.request(sitemap) as response:
                response.raise_for_status()
                body = self.read_document(response)
            if b"<!DOCTYPE" in body:
                raise ValueError("Карта METRO содержит определение типа XML")
            root = ET.fromstring(body)
            namespace = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
            seen.add(sitemap)
            if root.tag == f"{namespace}sitemapindex":
                children = [
                    (node.findtext(f"{namespace}loc") or "").strip()
                    for node in root.findall(f"{namespace}sitemap")
                ]
                if not children or not all(children):
                    raise ValueError(f"В индексе карт METRO есть пустые ссылки: {sitemap}")
                maps.extend(children)
                continue
            if root.tag != f"{namespace}urlset":
                raise ValueError(f"Неизвестный тип карты METRO: {sitemap}")
            for row in root.findall(f"{namespace}url"):
                loc = (row.findtext(f"{namespace}loc") or "").strip()
                parsed = urlsplit(loc)
                if not parsed.path.startswith("/products/"):
                    continue
                if parsed.scheme != "https" or parsed.netloc != "online.metro-cc.ru":
                    raise ValueError(f"Не удалось проверить адрес карточки из карты METRO: {loc}")
                lastmod = (row.findtext(f"{namespace}lastmod") or "").strip() or None
                if loc not in urls or (lastmod or "") > (urls[loc] or ""):
                    urls[loc] = lastmod
        if not urls:
            raise ValueError("Карты METRO не содержат ссылок на товары")
        return urls

    def card(self, url: str) -> dict:
        """Читает данные карточки или фиксирует причину пропуска.

        :param url: Точный URL из карты сайта
        :return: Поля для сохранения результата проверки
        """
        current = url
        checked_at = datetime.now(UTC).isoformat(timespec="seconds")
        for _ in range(3):
            if not PRODUCT_URL.fullmatch(current):
                return {"state": "unparsed", "reason": "unsupported_product_url"}
            if not self.allowed(current):
                return {"state": "robots_blocked", "reason": "robots_disallowed"}
            with self.request(current) as response:
                status = response.status_code
                if response.is_redirect:
                    location = response.headers.get("Location")
                    if location:
                        current = urljoin(current, location)
                        continue
                result = {"observed_at": checked_at, "resolved_url": current, "status_code": status}
                if status in {404, 410}:
                    return result | {"state": "missing", "reason": "product_page_missing"}
                if status != 200:
                    raise Paused(f"Unexpected card HTTP {status}", None)
                return result | read_card(response)
        return {"state": "unparsed", "reason": "redirect_limit", "observed_at": checked_at}


def cents(value: object) -> int | None:
    """Нормализует опубликованную цену в целые копейки.

    :param value: Поле цены из JSON-LD
    :return: Цена в копейках либо None
    """
    if type(value) not in {str, int, float}:
        return None
    try:
        price = Decimal(str(value))
        if not price.is_finite() or not 0 < price <= 10_000_000_000:
            return None
        amount = price * 100
        return int(amount) if amount == amount.to_integral_value() else None
    except DecimalException:
        return None


def read_card(response: httpx.Response) -> dict:
    """Читает JSON-LD и сохраняет даже товары без цены или доступной фасовки.

    :param response: Поток ответа карточки METRO
    :return: Данные товара или причина, по которой его не удалось прочитать
    """
    parser = ProductMarkup()
    details = MetroDetails()
    size = 0
    for chunk in response.iter_text(chunk_size=8192):
        size += len(chunk)
        if size > MAX_CARD:
            return {"state": "unparsed", "reason": "card_too_large"}
        parser.feed(chunk)
        details.feed(chunk)
    if len(parser.products) != 1:
        return {"state": "unparsed", "reason": "missing_product_markup"}
    product = parser.products[0]
    title = product.get("name")
    if not isinstance(title, str) or not title.strip():
        return {"state": "unparsed", "reason": "missing_product_name"}
    title = title.strip()
    sku = product.get("sku")
    brand = product.get("brand")
    if isinstance(brand, dict):
        brand = brand.get("name")
    offer = product.get("offers")
    offer = offer if isinstance(offer, dict) else {}
    availability = AVAILABILITY.fullmatch(str(offer.get("availability", "")))
    package = parse_package(title)
    price = cents(offer.get("price")) if offer.get("priceCurrency") == "RUB" else None
    return {
        "state": "imported",
        "sku": str(sku).strip() or None if type(sku) in {str, int} else None,
        "title": title,
        "brand": brand.strip() or None if isinstance(brand, str) else None,
        "price_kopecks": price,
        "availability": availability.group(1) if availability else None,
        "package_amount": package[0] if package else None,
        "package_unit": package[1] if package else None,
        "raw_json": json.dumps(product, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
        "display_json": json.dumps(
            details.facts(price, str(sku), title), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ),
    }


def metadata(db: sqlite3.Connection) -> dict[str, str]:
    """Возвращает состояние импорта из SQLite.

    :param db: Открытая база
    :return: Значения состояния по ключу
    """
    return dict(db.execute("SELECT key, value FROM metadata"))


def save_discovery(db: sqlite3.Connection, urls: dict[str, str | None]) -> None:
    """Заменяет перечень активных ссылок после полного чтения всех карт.

    :param db: Открытая база
    :param urls: Полностью проверенный новый перечень
    """
    with db:
        db.execute("DELETE FROM sample_queue")
        db.execute("DELETE FROM metadata WHERE key = 'sample_prepared'")
        db.execute("UPDATE cards SET current = 0")
        db.executemany(
            "INSERT INTO cards(url, lastmod) VALUES (?, ?) ON CONFLICT(url) DO UPDATE SET "
            "current = 1, lastmod = excluded.lastmod",
            urls.items(),
        )
        db.execute(
            "INSERT OR REPLACE INTO metadata VALUES ('discovered_at', ?)",
            (datetime.now(UTC).isoformat(timespec="seconds"),),
        )


def prepare_sample(db: sqlite3.Connection) -> None:
    """Перемешивает ссылки со всей карты в устойчивом порядке по хешу URL.

    :param db: Открытая база
    """
    if "sample_prepared" in metadata(db):
        return
    pending = db.execute("SELECT url FROM cards WHERE current = 1 AND state = 'pending'")
    with db:
        db.executemany(
            "INSERT INTO sample_queue(sort_key, url) VALUES (?, ?)",
            ((sha256(SAMPLE_VERSION + url.encode()).digest(), url) for (url,) in pending),
        )
        db.execute("INSERT INTO metadata VALUES ('sample_prepared', '1')")


def collect(
    db: sqlite3.Connection, site: MetroSite, limit: int | None, target_products: int | None = None
) -> None:
    """Продолжает очередь, фиксируя итог каждой карточки отдельной транзакцией.

    :param db: Открытая база
    :param site: Клиент чтения карты и карточек
    :param limit: Число карточек за запуск либо None для всей очереди
    :param target_products: Предел по уникальным SKU или карточкам без SKU
    """
    fields = (
        "state",
        "resolved_url",
        "observed_at",
        "status_code",
        "reason",
        "sku",
        "title",
        "brand",
        "price_kopecks",
        "availability",
        "package_amount",
        "package_unit",
    )
    statement = "UPDATE cards SET " + ", ".join(f"{key} = :{key}" for key in fields) + " WHERE url = :url"
    products: set[str] = set()
    if target_products is not None:
        products = {
            key
            for (key,) in db.execute(
                "SELECT coalesce(sku, url) FROM cards WHERE current = 1 AND state = 'imported'"
            )
        }
        prepare_sample(db)
    count = 0
    failing_cards = 0
    while (limit is None or count < limit) and (target_products is None or len(products) < target_products):
        if target_products is None:
            row = db.execute(
                "SELECT url FROM cards WHERE current = 1 AND state = 'pending' ORDER BY url LIMIT 1"
            ).fetchone()
        else:
            row = db.execute("SELECT url FROM sample_queue ORDER BY sort_key, url LIMIT 1").fetchone()
        if row is None:
            return
        url = row[0]
        try:
            result = site.card(url)
            failing_cards = 0
        except CardUnavailable as exc:
            failing_cards += 1
            if target_products is None or failing_cards >= 3:
                raise Paused(str(exc), retry_until(None, 900)) from exc
            result = {
                "state": "unparsed",
                "reason": f"temporary_card_failure: {exc}",
                "observed_at": datetime.now(UTC).isoformat(timespec="seconds"),
            }
        with db:
            db.execute(statement, {key: result.get(key) for key in fields} | {"url": url})
            db.execute("DELETE FROM sample_queue WHERE url = ?", (url,))
        if result["state"] == "imported":
            products.add(result.get("sku") or url)
        count += 1
        if count % 250 == 0:
            logger.info("METRO assortment import advanced", processed=count, unique_products=len(products))


def status(db: sqlite3.Connection) -> dict:
    """Считает покрытие по ссылкам и число уникальных товаров.

    :param db: Открытая база
    :return: Отчёт без запросов к магазину
    """
    counts = dict(db.execute("SELECT state, count(*) FROM cards WHERE current = 1 GROUP BY state"))
    unique, priced, brands = db.execute(
        "SELECT count(*), count(price_kopecks), count(DISTINCT brand) FROM assortment"
    ).fetchone()
    state = metadata(db)
    target = int(state.pop("target_products", TARGET_PRODUCTS))
    state.pop("sample_prepared", None)
    return {
        "source_urls": sum(counts.values()),
        "states": counts,
        "products": unique,
        "with_price": priced,
        "brands": brands,
        "target_products": target,
        "remaining_products": max(target - unique, 0),
        **state,
    }


def main() -> int:
    """Выполняет одну операцию импорта и печатает фактическое покрытие."""
    logger.remove()
    logger.add(sys.stderr, format="{time:YYYY-MM-DD HH:mm:ss} {level} {message} {extra}", diagnose=False)
    parser = argparse.ArgumentParser(description="Импорт ассортимента из публичных карт METRO")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    subcommands = parser.add_subparsers(dest="command", required=True)
    subcommands.add_parser("discover")
    subcommands.add_parser("status")
    loader = subcommands.add_parser("collect")
    loader.add_argument("--limit", type=int)
    loader.add_argument("--target-products", type=int, default=TARGET_PRODUCTS)
    loader.add_argument("--wait", action="store_true", help="Продолжать после временных сетевых пауз")
    args = parser.parse_args()
    if args.command == "collect":
        if args.limit is not None and args.limit < 1:
            parser.error("--limit должен быть больше нуля")
        if args.target_products < 1:
            parser.error("--target-products должен быть больше нуля")
        if args.wait and args.limit is not None:
            parser.error("--wait используется без ограничения числа запросов на запуск")
    args.db.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(args.db, timeout=5)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA)
        exit_code = 0
        if args.command != "status":
            previous = -1
            stagnant = 0
            while True:
                exit_code = run_network_command(
                    db,
                    args.command,
                    getattr(args, "limit", None),
                    args.db,
                    getattr(args, "target_products", None),
                )
                if exit_code != 2 or not getattr(args, "wait", False):
                    break
                report = status(db)
                until = report.get("cooldown_until")
                if not until or report.get("blocked"):
                    break
                stagnant = stagnant + 1 if report["products"] == previous else 0
                if stagnant >= 3:
                    logger.error("METRO assortment made no progress after three pauses")
                    break
                previous = report["products"]
                delay = (datetime.fromisoformat(until) - datetime.now(UTC)).total_seconds()
                logger.info("Waiting before resuming METRO assortment import", until=until)
                time.sleep(max(1, delay))
        if args.command == "collect" and exit_code == 0 and args.limit is None:
            report = status(db)
            if report["remaining_products"]:
                logger.error("No METRO assortment candidates remain before reaching the target")
                exit_code = 3
        print(json.dumps(status(db), ensure_ascii=False))
        return exit_code


def run_network_command(
    db: sqlite3.Connection, command: str, limit: int | None, path: Path, target_products: int | None = None
) -> int:
    """Защищает очередь от параллельных запусков и сохраняет остановки.

    :param db: Открытая база
    :param command: Операция обнаружения или загрузки
    :param limit: Лимит загрузки карточек
    :param path: Путь базы для блокировки одного сетевого процесса
    :param target_products: Размер выборки для команды collect
    :return: Код завершения команды
    """
    import fcntl

    with path.with_suffix(path.suffix + ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            logger.warning("METRO assortment network pass already running")
            return 2
        state = metadata(db)
        if state.get("blocked") or (
            state.get("cooldown_until")
            and datetime.fromisoformat(state["cooldown_until"]) > datetime.now(UTC)
        ):
            logger.warning("METRO assortment network pass paused")
            return 2
        if command == "collect" and not state.get("discovered_at"):
            logger.error("Run METRO assortment discovery before collecting cards")
            return 2
        if command == "collect" and target_products is not None:
            with db:
                db.execute(
                    "INSERT OR REPLACE INTO metadata VALUES ('target_products', ?)", (str(target_products),)
                )
            if status(db)["remaining_products"] == 0:
                return 0
        with db:
            db.execute("DELETE FROM metadata WHERE key IN ('cooldown_until', 'paused_reason')")
        try:
            with httpx.Client(
                headers={"User-Agent": USER_AGENT}, timeout=15, follow_redirects=False
            ) as client:
                site = MetroSite(client)
                if command == "discover":
                    save_discovery(db, site.discover())
                else:
                    collect(db, site, limit, target_products)
        except Paused as exc:
            with db:
                db.execute("INSERT OR REPLACE INTO metadata VALUES ('paused_reason', ?)", (str(exc),))
                key, value = ("cooldown_until", exc.until.isoformat()) if exc.until else ("blocked", "1")
                db.execute("INSERT OR REPLACE INTO metadata VALUES (?, ?)", (key, value))
            logger.warning("METRO assortment network pass paused by response", reason=str(exc))
            return 2
        except (ValueError, ET.ParseError, httpx.HTTPStatusError) as exc:
            logger.error("METRO assortment network pass stopped", reason=str(exc))
            return 2
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
