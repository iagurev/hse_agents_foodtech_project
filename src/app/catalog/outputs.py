import sqlite3
from contextlib import closing
from pathlib import Path


def protect_prepared_output(root: Path, output: Path) -> None:
    """Запрещает сырому экспортёру заменять ресурсы подготовленного выпуска.

    :param root: Репозиторий
    :param output: Файл, выбранный старым импортёром
    """
    resources = root / "src/app/catalog"
    if output.resolve() not in {
        (resources / name).resolve() for name in ("metro_search.json.gz", "metro_snapshot.json")
    }:
        return
    source = root / "data/sources.sqlite"
    if source.is_file():
        with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            if db.execute("SELECT 1 FROM metadata WHERE key='store_catalog_version'").fetchone():
                raise ValueError(
                    "Это подготовленный выпуск. Укажите отдельный --output для сырого снимка и используйте prepare_multistore_catalog --metro-db для публикации."
                )
