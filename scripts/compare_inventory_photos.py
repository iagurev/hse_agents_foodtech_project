import argparse
import asyncio
import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass, field
from math import ceil
from pathlib import Path
from statistics import mean, median
from time import perf_counter
from typing import Annotated, Literal, get_args

import httpx
from openai import AsyncOpenAI
from pydantic import Field, PositiveFloat, TypeAdapter

from app.catalog.store import Catalog
from app.config import get_config
from app.integrations.tls import system_tls_context
from app.models import Record
from app.web.inventory_photo import PhotoReader, Reading, clean_photo, read_photo
from app.web.jev import JevReader
from app.web.lifespan import create_photo_reader

Scene = Literal["fridge", "package", "opened", "nonstandard", "empty"]


class Sample(Record):
    file: Path
    scene: Scene
    items: dict[str, Annotated[PositiveFloat, Field(allow_inf_nan=False)]]


def dataset(manifest: Path, products: set[str], limit: int) -> list[tuple[Sample, bytes]]:
    """Проверяет всю разметку и уникальность очищенных фото до первого платного вызова.

    :param manifest: JSON со снимками и эталонными количествами
    :param products: Допустимые идентификаторы
    :param limit: Предельный размер исходного файла в байтах
    :return: Общая для обеих моделей выборка
    """
    samples = TypeAdapter(list[Sample]).validate_json(manifest.read_bytes())
    if len(samples) < 30 or {s.scene for s in samples} != set(get_args(Scene)):
        raise ValueError("Нужны минимум 30 фотографий и все пять категорий")
    seen = set()
    photos = []
    for sample in samples:
        path = (manifest.parent / sample.file).resolve()
        if not path.is_relative_to(manifest.parent.resolve()) or path.stat().st_size > limit:
            raise ValueError(f"Недопустимый путь или размер: {sample.file}")
        if (sample.scene == "empty") != (not sample.items) or sample.items.keys() - products:
            raise ValueError(f"Проверьте разметку: {sample.file}")
        photo = clean_photo(bytearray(path.read_bytes()), JevReader.image_bounds)
        digest = hashlib.sha256(photo).digest()
        if digest in seen:
            raise ValueError(f"Повторный снимок: {sample.file}")
        seen.add(digest)
        photos.append((sample, photo))
    return photos


@dataclass
class Metrics:
    hits: int = 0
    predicted: int = 0
    expected: int = 0
    edits: int = 0
    errors: list[float] = field(default_factory=list)
    times: list[float] = field(default_factory=list)
    tokens: list[int] = field(default_factory=list)
    costs: list[float | None] = field(default_factory=list)

    def add(self, truth: dict[str, float], rows: list[dict], reading: Reading, seconds: float) -> None:
        totals: dict[str, float] = defaultdict(float)
        missing = set()
        unmatched = 0
        for row in rows:
            if row["product"] is None:
                unmatched += 1
                continue
            key = row["product"]["product_id"]
            if row["amount"] is None:
                missing.add(key)
            else:
                totals[key] += row["amount"]
        found = totals.keys() | missing
        hits = found & truth.keys()
        self.predicted += len(found) + unmatched
        self.expected += len(truth)
        self.hits += len(hits)
        self.edits += len(found ^ truth.keys()) + unmatched
        for key in hits:
            if key in missing:
                self.edits += 1
            else:
                error = abs(totals[key] - truth[key]) / truth[key]
                self.errors.append(error)
                self.edits += int(error > 1e-9)
        self.times.append(seconds)
        self.tokens.append(reading.input_tokens)
        self.costs.append(reading.cost_usd)

    def report(self) -> dict:
        return {
            "precision": self.hits / max(self.predicted, 1),
            "recall": self.hits / self.expected,
            "amount_mape": mean(self.errors) if self.errors else None,
            "amount_pairs": len(self.errors),
            "edits": self.edits,
            "median_seconds": median(self.times),
            "p95_seconds": sorted(self.times)[ceil(len(self.times) * 0.95) - 1],
            "mean_input_tokens": mean(self.tokens),
            "max_input_tokens": max(self.tokens),
            "mean_usd": mean(self.costs) if None not in self.costs else None,
            "per_photo": [
                {"seconds": seconds, "input_tokens": tokens, "usd": cost}
                for seconds, tokens, cost in zip(self.times, self.tokens, self.costs, strict=True)
            ],
        }


def meets_criteria(gemini: dict, jev: dict) -> bool:
    cheaper = (
        gemini["mean_usd"] is not None
        and jev["mean_usd"] is not None
        and jev["mean_usd"] < gemini["mean_usd"]
    )
    return (
        jev["precision"] >= gemini["precision"]
        and jev["recall"] >= gemini["recall"]
        and jev["edits"] <= gemini["edits"]
        and (cheaper or jev["median_seconds"] < gemini["median_seconds"])
    )


async def compare(
    photos: list[tuple[Sample, bytes]],
    readers: dict[str, PhotoReader],
    catalog: Catalog,
    timeout: float,
) -> dict:
    metrics = {name: Metrics() for name in readers}
    for index, (sample, photo) in enumerate(photos):
        order = list(readers)
        if index % 2:
            order.reverse()
        for name in order:
            start = perf_counter()
            async with asyncio.timeout(timeout):
                rows, reading = await read_photo(readers[name], photo, catalog)
            elapsed = perf_counter() - start
            if reading.input_tokens <= 0:
                raise ValueError(f"Нет данных о токенах {name}")
            metrics[name].add(sample.items, rows, reading, elapsed)
    return {name: metric.report() for name, metric in metrics.items()}


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()
    config = get_config()
    if not config.openrouter_api_key:
        parser.error("Нужен OPENROUTER_API_KEY")
    catalog = Catalog(
        config.recipes_database_path, config.products_database_path, config.sources_database_path
    )
    await catalog.validate()
    photos = dataset(args.manifest, set(await catalog.products(active_only=True)), config.image_max_bytes)
    async with httpx.AsyncClient(verify=system_tls_context()) as client:
        router = AsyncOpenAI(
            api_key=config.openrouter_api_key.get_secret_value(),
            base_url=config.openrouter_base_url,
            http_client=client,
            max_retries=0,
            timeout=config.model_timeout_seconds,
        )
        readers = {}
        for name in ("gemini", "jev"):
            reader = create_photo_reader(
                config.model_copy(update={"inventory_vision_provider": name}), client, router
            )
            if reader is None:
                parser.error(f"Недоступен {name}")
            readers[name] = reader
        results = await compare(photos, readers, catalog, config.model_timeout_seconds)
    print(
        json.dumps(
            {
                "photos": len(photos),
                "models": [config.inventory_vision_model, config.jev_model],
                "jev_meets_criteria": meets_criteria(**results),
                "results": results,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
