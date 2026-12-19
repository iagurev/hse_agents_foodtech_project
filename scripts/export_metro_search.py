import argparse
import gzip
import sqlite3
from contextlib import closing
from hashlib import sha256
from pathlib import Path

from app.catalog.metro_search import ITEMS, SNAPSHOT
from app.catalog.outputs import protect_prepared_output
from scripts.import_metro_assortment import DEFAULT_DB, TARGET_PRODUCTS

OUTPUT = Path(__file__).resolve().parents[1] / "src/app/catalog" / SNAPSHOT


def main() -> None:
    """Публикует компактный снимок только с полями карточек из SQLite импорта."""
    parser = argparse.ArgumentParser(description="Собрать общий поисковый снимок METRO")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    try:
        protect_prepared_output(Path(__file__).resolve().parents[1], args.output)
    except ValueError as exc:
        parser.error(str(exc))
    with closing(sqlite3.connect(f"{args.db.resolve().as_uri()}?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = [dict(row) for row in db.execute("SELECT * FROM assortment WHERE sku IS NOT NULL")]
    if len(rows) < TARGET_PRODUCTS:
        parser.error(f"Ожидалось {TARGET_PRODUCTS} карточек, сохранено {len(rows)}")
    rows.sort(key=lambda row: sha256(row["source_url"].encode()).digest())
    items = ITEMS.validate_python(rows[:TARGET_PRODUCTS])
    args.output.write_bytes(gzip.compress(ITEMS.dump_json(items), mtime=0))
    print(f"{len(items)} карточек, {args.output.stat().st_size} байт")


if __name__ == "__main__":
    main()
