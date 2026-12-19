import hashlib
import json
import math
from collections import Counter
from decimal import Decimal

import aiosqlite

from app.catalog.metro_search import ProductMatch


async def check_stores(db: aiosqlite.Connection, product_ids: set[str]) -> dict:
    """Проверяет происхождение и межфайловые связи каталога магазинов.

    :param db: Подключённые три каталога в режиме чтения
    :param product_ids: Существующие общие продукты
    :return: Счётчики магазинов; пустой отчёт для прежнего выпуска
    """
    sources = await db.execute_fetchall("SELECT 1 FROM source_data.sqlite_master WHERE name='store_skus'")
    links = await db.execute_fetchall(
        "SELECT 1 FROM product_data.sqlite_master WHERE name='store_product_links'"
    )
    if not sources and not links:
        return {}
    if not sources or not links:
        raise ValueError("Неполный каталог магазинов")
    cards = {}
    for row in await db.execute_fetchall("SELECT * FROM store_skus ORDER BY sku_id"):
        sid, store = row["sku_id"], row["store"]
        raw = json.loads(row["raw_payload"])
        canonical = json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        if hashlib.sha256(canonical.encode()).hexdigest() != row["raw_sha256"]:
            raise ValueError("Повреждён исходник магазинного SKU")
        key = str(raw.get("id" if store == "vkusvill" else "sku", ""))
        expected = key if store == "vkusvill" else "metro:" + key
        card = ProductMatch.model_validate_json(row["payload"])
        if sid != expected or row["source_sku_id"] != key or card.sku_id != sid or card.store != store:
            raise ValueError("Нарушена изоляция SKU магазинов")
        if card.source_url != row["source_url"]:
            raise ValueError("Нормализованный источник SKU отличается от строки БД")
        if store == "metro":
            expected_price = raw["price_kopecks"] / 100 if raw["price_kopecks"] is not None else None
            if (
                card.title != raw["title"]
                or card.price_rub != expected_price
                or card.source_url != raw["source_url"]
                or card.brand != raw.get("brand")
                or card.availability != raw.get("availability")
                or row["observed_at"] != raw["observed_at"]
                or (card.price_rub is not None and card.price_observed_at != raw["observed_at"])
            ):
                raise ValueError("Нормализованные факты METRO отличаются от исходника")
            if source := raw.get("product_json"):
                offer = source.get("offers") or {}
                if str(source.get("sku")) != key or source.get("name", "").strip() != card.title:
                    raise ValueError("JSON-LD METRO относится к другому товару")
                if raw["price_kopecks"] is not None and (
                    offer.get("priceCurrency") != "RUB"
                    or Decimal(str(offer.get("price"))) * 100 != raw["price_kopecks"]
                ):
                    raise ValueError("Цена METRO отличается от исходного JSON-LD")
            facts = raw.get("display_facts") or {}
            if facts.get("quantity_conflict") and card.package_amount is not None:
                raise ValueError("Использована противоречивая единица цены METRO")
            if ssr := facts.get("ssr_product"):
                if str(ssr.get("article")) != key or ssr.get("name") != card.title:
                    raise ValueError("SSR METRO относится к другому товару")
        if (card.package_amount is None) != (card.package_unit is None):
            raise ValueError("Неполная фасовка магазинного SKU")
        if card.package_amount is not None and (
            not math.isfinite(card.package_amount) or card.package_amount <= 0
        ):
            raise ValueError("Некорректная фасовка магазинного SKU")
        if card.price_rub is not None and card.price_rub <= 0:
            raise ValueError("Некорректная цена магазинного SKU")
        cards[sid] = row
    # Предыдущие наблюдения сохраняются независимо от текущей карточки SKU.
    if await db.execute_fetchall(
        "SELECT 1 FROM source_data.sqlite_master WHERE name='store_sku_observations'"
    ):
        for row in await db.execute_fetchall("SELECT * FROM store_sku_observations"):
            raw = json.loads(row["raw_payload"])
            canonical = json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            if (
                hashlib.sha256(canonical.encode()).hexdigest() != row["raw_sha256"]
                or row["sku_id"] != "metro:" + str(raw.get("sku"))
                or row["observed_at"] != raw.get("observed_at")
            ):
                raise ValueError("Повреждена история наблюдений METRO")
    seen = set()
    counts = Counter()
    for row in await db.execute_fetchall("SELECT * FROM store_product_links ORDER BY sku_id"):
        sid, store, pid = row["sku_id"], row["store"], row["product_id"]
        evidence = json.loads(row["evidence"])
        if any(evidence.get(key) != row[key] for key in ("product_id", "status", "category")):
            raise ValueError("Разметка магазинного SKU не соответствует доказательству")
        if sid not in cards or store != cards[sid]["store"]:
            raise ValueError("Некорректная межфайловая связь магазина")
        if (
            evidence.get("source_sha256") != cards[sid]["raw_sha256"]
            or not evidence.get("reason")
            or not evidence.get("rule_version")
        ):
            raise ValueError("Нет доказательства разметки магазинного SKU")
        if row["status"] == "accepted" and (pid not in product_ids or row["category"] != "food"):
            raise ValueError("Принята неверная связь магазинного SKU")
        if row["status"] != "accepted" and pid is not None:
            raise ValueError("Непринятая связь попала в общий справочник")
        counts[store + ":" + row["status"]] += 1
        seen.add(sid)
    if seen != set(cards):
        raise ValueError("Не все магазинные SKU размечены")
    legacy = dict(await db.execute_fetchall("SELECT sku_id,product_id FROM product_skus"))
    current = dict(
        await db.execute_fetchall(
            "SELECT sku_id,product_id FROM store_product_links WHERE store='vkusvill' AND status='accepted'"
        )
    )
    if legacy != current:
        raise ValueError("Изменены прежние связи ВкусВилла")
    return dict(counts)
