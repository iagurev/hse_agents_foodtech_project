import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import sleep
from urllib.robotparser import RobotFileParser

import httpx
from loguru import logger

from app.catalog.market_snapshot import METRO_PRODUCT_URL, MetroOffer, MetroSnapshot
from app.catalog.metro_cards import ProductMarkup, parse_package
from app.catalog.outputs import protect_prepared_output

ROOT = Path(__file__).resolve().parents[1]
BASE_URL = "https://online.metro-cc.ru"
USER_AGENT = "HSE-Foodtech-Catalog/1.0"
MAX_PAGE_SIZE = 3 * 1024 * 1024


def parse_card(html: str, product_id: str, url: str) -> MetroOffer:
    """Читает артикул, цену в рублях и фасовку одной публичной карточки.

    :param html: Страница товара
    :param product_id: Идентификатор подтверждённого ингредиента
    :param url: Адрес считанной карточки
    :return: Предложение; сложные фасовки и отсутствующие цены отклоняются
    """
    parser = ProductMarkup()
    parser.feed(html)
    if len(parser.products) != 1:
        raise ValueError(f"Ожидалась одна карточка Product: {url}")
    card = parser.products[0]
    title, sku, offer = card.get("name"), card.get("sku"), card.get("offers")
    if not isinstance(title, str) or type(sku) not in (int, str):
        raise ValueError(f"В карточке отсутствует название или артикул: {url}")
    if (
        not isinstance(offer, dict)
        or offer.get("priceCurrency") != "RUB"
        or not str(offer.get("availability", "")).endswith("/InStock")
        or type(offer.get("price")) not in (int, float, str)
    ):
        raise ValueError(f"В карточке нет доступного предложения с ценой в рублях: {url}")
    package = parse_package(title)
    if not package:
        raise ValueError(f"Не удалось однозначно определить фасовку: {url}")
    amount, unit = package
    return MetroOffer(
        product_id=product_id,
        sku=str(sku),
        title=title.strip(),
        price_rub=float(offer["price"]),
        package_amount=amount,
        package_unit=unit,
        source_url=url,
    )


def download(client: httpx.Client, url: str) -> str:
    """Читает ограниченный ответ без перехода по перенаправлениям.

    :param client: Обычный HTTP-клиент для публичных страниц
    :param url: Адрес ресурса METRO
    :return: Текст ответа
    """
    data = bytearray()
    with client.stream("GET", url) as response:
        response.raise_for_status()
        for chunk in response.iter_bytes():
            if len(data) + len(chunk) > MAX_PAGE_SIZE:
                raise ValueError(f"Страница превышает предел размера: {url}")
            data.extend(chunk)
    return data.decode("utf-8")


def main() -> None:
    """Обновляет только явно выбранные карточки и атомарно заменяет снимок."""
    args = argparse.ArgumentParser(
        description="Обновить демонстрационный каталог METRO из публичных карточек"
    )
    args.add_argument("--sources", type=Path, default=ROOT / "scripts/metro_demo_sources.json")
    args.add_argument("--output", type=Path, default=ROOT / "src/app/catalog/metro_snapshot.json")
    options = args.parse_args()
    try:
        protect_prepared_output(ROOT, options.output)
    except ValueError as exc:
        args.error(str(exc))
    sources = json.loads(options.sources.read_text(encoding="utf-8"))
    if not isinstance(sources, list) or not 1 <= len(sources) <= 30:
        raise ValueError("Укажите от 1 до 30 известных карточек")
    urls = [row["url"] for row in sources]
    if len(set(urls)) != len(urls) or not all(METRO_PRODUCT_URL.fullmatch(url) for url in urls):
        raise ValueError("Допустимы только уникальные прямые ссылки на карточки METRO")
    offers = []
    with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=15, follow_redirects=False) as client:
        robots = RobotFileParser(f"{BASE_URL}/robots.txt")
        robots.parse(download(client, robots.url).splitlines())
        if not all(robots.can_fetch(USER_AGENT, url) for url in urls):
            raise ValueError("robots.txt не разрешает обращение к одной из карточек")
        observed_at = datetime.now(UTC).replace(microsecond=0)
        delay = max(0.5, robots.crawl_delay(USER_AGENT) or 0)
        for row in sources:
            sleep(delay)
            offers.append(parse_card(download(client, row["url"]), row["product_id"], row["url"]))
    snapshot = MetroSnapshot(observed_at=observed_at, offers=offers)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=options.output.parent, delete=False) as file:
        temp = Path(file.name)
        try:
            file.write(snapshot.model_dump_json(indent=2) + "\n")
            file.close()
            temp.replace(options.output)
        finally:
            temp.unlink(missing_ok=True)
    logger.bind(offers=len(offers), observed_at=observed_at.isoformat()).info(
        "METRO catalog snapshot updated"
    )


if __name__ == "__main__":
    main()
