import base64
import json
from io import BytesIO
from pathlib import Path

import aiosqlite
import httpx
import pytest
from openai import AsyncOpenAI
from PIL import Image

from app.catalog.store import Catalog
from app.config import Config
from app.models import NormalizedProduct
from app.web.inventory_photo import read_photo
from app.web.jev import Choice
from app.web.lifespan import create_photo_reader
from scripts.compare_inventory_photos import compare, dataset, meets_criteria


def test_switch_requires_quality_and_benefit() -> None:
    baseline = dict(precision=0.9, recall=0.8, edits=10, mean_usd=0.01, median_seconds=2)
    assert not meets_criteria(baseline, baseline)
    assert meets_criteria(baseline, dict(baseline, mean_usd=0.009))
    assert meets_criteria(baseline, dict(baseline, mean_usd=None, median_seconds=1))
    for regression in ({"precision": 0.89}, {"recall": 0.79}, {"edits": 11}):
        assert not meets_criteria(baseline, dict(baseline, median_seconds=1, **regression))


def test_nearby_estimates() -> None:
    estimate = Choice(
        type="choice",
        choice="100",
        confidence=0.55,
        probabilities={"50": 0.1, "100": 0.55, "150": 0.25, "unknown": 0.1},
    )
    assert estimate.amount("g") == 100
    estimate.probabilities = {"100": 0.55, "500": 0.45}
    assert estimate.amount("g") is None
    counts = Choice(type="choice", choice="2", confidence=0.6, probabilities={"2": 0.6, "3": 0.4})
    assert counts.amount("pcs") is None


def presence(probability: float) -> dict:
    return dict(type="noul", noul=probability)


def answer(choice: str, confidence: float = 1.0) -> dict:
    return dict(type="choice", choice=choice, confidence=confidence, probabilities={choice: confidence})


async def test_choices(product: NormalizedProduct, catalog_writer) -> None:
    products = [
        product.model_copy(update={"product_id": str(i), "unit": unit})
        for i, unit in enumerate(["g", "ml", "pcs", "g", "ml", "g"])
    ]
    catalog = catalog_writer(products, [])
    async with aiosqlite.connect(catalog.products_path) as db:
        await db.execute("DELETE FROM product_directory WHERE product_id='5'")
        await db.commit()
    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert request.method == "POST" and str(request.url) == "https://openrouter.ai/api/v1/decisions"
        assert request.headers["authorization"] == "Bearer mock"
        assert not any(key.startswith("typesafe-") for key in request.headers)
        body = json.loads(request.content)
        assert body["model"] == "typesafe/jev-1.16"
        assert [part["type"] for part in body["state"]] == ["text", "image_url"]
        assert "assets" not in body
        url = body["state"][1]["image_url"]["url"]
        assert url.startswith("data:image/jpeg;base64,")
        assert base64.b64decode(url.split(",")[1]) == b"jpeg"
        questions = body["questions"]
        if len(calls) == 1:
            assert len(questions) == 5 and all(q["type"] == "noul" for q in questions.values())
            found = {key: presence(0.85 if key != "1" else 0.849) for key in questions}
            return httpx.Response(200, json=dict(answers=found, usage=dict(input_tokens=200, cost=0.01)))
        assert set(questions) == {"2", "3", "4", "5"}
        assert all(q["type"] == "choice" for q in questions.values())
        assert "330" in questions["2"]["criteria"] and "330" not in questions["4"]["criteria"]
        assert "6" in questions["3"]["criteria"] and "6" not in questions["2"]["criteria"]
        answers = {
            "2": answer("330"),
            "3": answer("6"),
            "4": answer("unknown"),
            "5": answer("500", 0.6),
        }
        return httpx.Response(200, json=dict(answers=answers, usage=dict(input_tokens=234)))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        config = Config(_env_file=None, inventory_vision_provider="jev", openrouter_api_key="mock")
        reader = create_photo_reader(config, client, None)
        assert reader is not None
        rows, reading = await read_photo(reader, b"jpeg", catalog)
        assert len(calls) == 2 and reading.input_tokens == 434 and reading.cost_usd is None
        assert [(r["product"]["product_id"], r["amount"]) for r in rows] == [
            ("1", 330),
            ("2", 6),
            ("3", None),
            ("4", None),
        ]
        config = config.model_copy(update={"openrouter_api_key": None})
        assert create_photo_reader(config, client, None) is None


@pytest.mark.parametrize("failure", ["timeout", "429", "missing", "unknown_choice", "invalid"])
async def test_no_retry(failure: str, catalog: Catalog) -> None:
    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1 and failure in ("unknown_choice", "invalid"):
            return httpx.Response(200, json=dict(answers={"1": presence(1)}, usage=dict(input_tokens=123)))
        if failure == "timeout":
            raise httpx.ReadTimeout("timeout")
        if failure == "429":
            return httpx.Response(429)
        answers = {"missing": {}, "unknown_choice": {"1": answer("437")}, "invalid": {"1": answer("50", 2)}}
        return httpx.Response(200, json=dict(answers=answers[failure], usage=dict(input_tokens=123)))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        config = Config(_env_file=None, inventory_vision_provider="jev", openrouter_api_key="mock")
        reader = create_photo_reader(config, client, None)
        assert reader is not None
        with pytest.raises((httpx.HTTPError, ValueError)):
            await read_photo(reader, b"jpeg", catalog)
        assert len(calls) == (2 if failure in ("unknown_choice", "invalid") else 1)


async def test_paired_run(tmp_path: Path, catalog: Catalog) -> None:
    manifest = tmp_path / "labels.json"
    cases = []
    for i, scene in enumerate(["fridge", "package", "opened", "nonstandard", "empty"] * 6):
        name = f"{i}.png"
        Image.new("RGB", (10, 10), (i * 8, 30, 0)).save(tmp_path / name)
        cases.append(dict(file=name, scene=scene, items={} if scene == "empty" else {"oats": 100}))
    manifest.write_text(json.dumps(cases))
    photos = dataset(manifest, {"oats"}, 10000)
    with Image.open(BytesIO(photos[0][1])) as image:
        assert image.size == (280, 280)
    calls = {"jev": [], "gemini": []}

    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if request.url.path == "/api/v1/decisions":
            if body["questions"]["1"]["type"] == "noul":
                calls["jev"].append(body["state"][1]["image_url"]["url"].split(",")[1])
                detected = presence(0.1 if len(calls["jev"]) % 5 == 0 else 0.98)
                return httpx.Response(
                    200, json=dict(answers={"1": detected}, usage=dict(input_tokens=80, cost=0.00001))
                )
            return httpx.Response(
                200, json=dict(answers={"1": answer("150")}, usage=dict(input_tokens=500, cost=0.000019))
            )
        parts = body["messages"][-1]["content"]
        calls["gemini"].append(parts[1]["image_url"]["url"].split(",")[1])
        message = dict(role="assistant", content='{"items":[]}')
        return httpx.Response(
            200,
            json=dict(
                id="photo",
                provider="Google",
                created=1,
                model=body["model"],
                object="chat.completion",
                choices=[dict(index=0, finish_reason="stop", native_finish_reason="STOP", message=message)],
                usage=dict(prompt_tokens=250, completion_tokens=5, total_tokens=255, cost=0.01),
            ),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        router = AsyncOpenAI(api_key="mock", http_client=client, max_retries=0)
        config = Config(_env_file=None, openrouter_api_key="mock")
        gemini = create_photo_reader(config, client, router)
        jev = create_photo_reader(
            config.model_copy(update={"inventory_vision_provider": "jev"}), client, router
        )
        assert gemini and jev
        report = await compare(photos, {"jev": jev, "gemini": gemini}, catalog, 10)
    assert len(calls["jev"]) == 30 and calls["jev"] == calls["gemini"]
    assert report["jev"]["precision"] == report["jev"]["recall"] == 1
    assert report["jev"]["edits"] == 24 and report["jev"]["amount_mape"] == 0.5
    assert report["jev"]["mean_usd"] == pytest.approx(0.00001 + 24 / 30 * 0.000019)
    assert report["gemini"]["recall"] == 0 and report["gemini"]["mean_usd"] == pytest.approx(0.01)
    cases[-1]["file"] = cases[0]["file"]
    manifest.write_text(json.dumps(cases))
    with pytest.raises(ValueError, match="Повторный"):
        dataset(manifest, {"oats"}, 10000)
