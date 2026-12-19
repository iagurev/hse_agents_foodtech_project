import math
import time

import aiosqlite
from fastapi import HTTPException

from app.catalog.store import Catalog
from app.models import NormalizedProduct, Result
from app.shopping.metro import mapped_metro
from app.web.contracts import BalanceUpdate, Cooking, InventoryAddition
from app.web.storage import WebStore


async def balance(db: aiosqlite.Connection, uid: str, pid: str) -> float:
    rows = await db.execute_fetchall(
        "SELECT amount FROM inventory WHERE user_id=? AND product_id=?", (uid, pid)
    )
    return rows[0][0] if rows else 0


async def move(
    db: aiosqlite.Connection, uid: str, pid: str, delta: float, reason: str, source: str | None = None
) -> int:
    """Изменяет остаток и записывает фактическое движение в транзакции вызывающего кода."""
    before = await balance(db, uid, pid)
    after = max(0, round(before + delta, 9))
    if not math.isfinite(after):
        raise HTTPException(422, "Слишком большое количество")
    await db.execute("INSERT OR REPLACE INTO inventory VALUES(?,?,?)", (uid, pid, after))
    cursor = await db.execute(
        "INSERT INTO inventory_movements(user_id,product_id,delta,reason,source,created_at) VALUES(?,?,?,?,?,?)",
        (uid, pid, after - before, reason, source, time.time()),
    )
    return cursor.lastrowid


async def purchase_amount(catalog: Catalog, sku: str, items: list[dict]) -> tuple[str, float] | None:
    """Определяет объём всех строк одной галочки в единице справочника."""
    ids = {row.get("product_id") for row in items}
    if ids == {None}:
        prepared = await catalog.store_product_ids(sku)
        if prepared is not None:
            ids = prepared
        elif sku.startswith("metro:"):
            ids = {pid for pid, cards in mapped_metro().items() if any(c.sku_id == sku for c in cards)}
        else:
            async with catalog.connection() as db:
                ids = {
                    r[0]
                    for r in await db.execute_fetchall(
                        "SELECT product_id FROM product_skus WHERE sku_id=?", (sku,)
                    )
                }
    if len(ids) != 1 or None in ids:
        return None
    product = (await catalog.products()).get(ids.pop())
    if not product:
        return None
    total = 0.0
    for item in items:
        card = item.get("product") or {}
        size = card.get("package_amount")
        unit = card.get("package_unit")
        if not size or size <= 0 or not unit:
            return None
        if unit != product.unit:
            conversion = product.conversions.get(unit)
            if not conversion:
                return None
            size *= conversion.factor
        total += size * item["packages"]
    return (product.product_id, total) if math.isfinite(total) and total > 0 else None


async def mark_purchase(
    store: WebStore, catalog: Catalog, uid: str, cart: str, sku: str, checked: bool
) -> dict:
    current = await store.require_current(uid, "cart", cart)
    items = [
        i for i in current["items"] if (i.get("sku_id") or (i.get("product") or {}).get("sku_id")) == sku
    ]
    if not items:
        raise HTTPException(404, "Товар не найден")
    credit = await purchase_amount(catalog, sku, items) if checked else None
    warning = None
    async with store.connection() as db:
        await db.execute("BEGIN IMMEDIATE")
        if await store.current_object_id(db, cart) != cart:
            raise HTTPException(409, "Откройте актуальную версию покупки")
        marks = dict(
            await db.execute_fetchall("SELECT sku_id,movement_id FROM purchased WHERE object_id=?", (cart,))
        )
        if checked and sku not in marks:
            movement = None
            if credit:
                movement = await move(db, uid, *credit, "purchase", cart)
            else:
                warning = "Не удалось определить продукт или фасовку. Добавьте в запасы вручную."
            await db.execute(
                "INSERT INTO purchased(object_id,sku_id,movement_id) VALUES(?,?,?)", (cart, sku, movement)
            )
            marks[sku] = movement
        elif not checked and sku in marks:
            movement = marks.pop(sku)
            if movement:
                rows = await db.execute_fetchall(
                    "SELECT product_id,delta FROM inventory_movements WHERE id=? AND user_id=?",
                    (movement, uid),
                )
                pid, amount = rows[0]
                await move(db, uid, pid, -amount, "undo", str(movement))
                await db.execute("UPDATE purchased SET movement_id=NULL WHERE movement_id=?", (movement,))
            await db.execute("DELETE FROM purchased WHERE object_id=? AND sku_id=?", (cart, sku))
        await db.commit()
    return dict(purchased=list(marks), warning=warning)


def summary(product: NormalizedProduct) -> dict:
    return dict(product_id=product.product_id, name=product.name, unit=product.unit)


async def set_balance(store: WebStore, uid: str, pid: str, body: BalanceUpdate) -> dict:
    async with store.connection() as db:
        await db.execute("BEGIN IMMEDIATE")
        before = await balance(db, uid, pid)
        if body.previous is not None and before != body.previous and before != body.amount:
            raise HTTPException(409, "Остаток изменился. Откройте запасы заново.")
        if before != body.amount:
            await move(db, uid, pid, body.amount - before, "manual")
        await db.commit()
    return dict(amount=body.amount)


async def add_stock(store: WebStore, catalog: Catalog, uid: str, body: InventoryAddition) -> None:
    """Атомарно прибавляет подтверждённые количества с защитой от повторной доставки."""
    key = "photo:" + body.operation_id
    products = await catalog.products()
    totals: dict[str, float] = {}
    for item in body.items:
        if item.product_id not in products:
            raise HTTPException(422, "Выберите продукт из справочника")
        totals[item.product_id] = totals.get(item.product_id, 0) + item.amount
    async with store.connection() as db:
        await db.execute("BEGIN IMMEDIATE")
        previous = await db.execute_fetchall(
            "SELECT result FROM operations WHERE user_id=? AND operation_id=?", (uid, key)
        )
        if previous:
            if Result.model_validate_json(previous[0][0]).data != totals:
                raise HTTPException(409, "Пополнение уже сохранено с другими количествами")
            return
        for pid, amount in totals.items():
            await move(db, uid, pid, amount, "photo", key)
        await db.execute(
            "INSERT INTO operations VALUES(?,?,?)", (uid, key, Result(data=totals).model_dump_json())
        )
        await db.commit()


async def consume(store: WebStore, catalog: Catalog, uid: str, body: Cooking) -> dict:
    key = "cook:" + body.operation_id
    recipe = (await catalog.recipes_by_ids([body.recipe_id])).get(body.recipe_id)
    if not recipe:
        raise HTTPException(404, "Рецепт не найден")
    products = await catalog.products()
    needed: dict[str, float] = {}
    for item in recipe.ingredients:
        if item.amount < 0 or item.product_id not in products:
            raise HTTPException(422, "Уточните состав рецепта")
        needed[item.product_id] = needed.get(item.product_id, 0) + item.amount * body.servings
    async with store.connection() as db:
        await db.execute("BEGIN IMMEDIATE")
        previous = await db.execute_fetchall(
            "SELECT result FROM operations WHERE user_id=? AND operation_id=?", (uid, key)
        )
        if previous:
            data = Result.model_validate_json(previous[0][0]).data
            if data["recipe_id"] != body.recipe_id or data["servings"] != body.servings:
                raise HTTPException(409, "Приготовление уже сохранено с другими параметрами")
            return data
        items = []
        for pid, amount in needed.items():
            if not math.isfinite(amount):
                raise HTTPException(422, "Слишком много порций")
            used = min(amount, await balance(db, uid, pid))
            if used:
                await move(db, uid, pid, -used, "cook", key)
            items.append(summary(products[pid]) | dict(used=used, missing=round(amount - used, 9)))
        data = dict(recipe_id=body.recipe_id, servings=body.servings, items=items)
        await db.execute(
            "INSERT INTO operations VALUES(?,?,?)", (uid, key, Result(data=data).model_dump_json())
        )
        await db.commit()
        return data
