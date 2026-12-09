"""The diffusion service's HTTP contract, on the deterministic engine (no model, no GPU)."""

from __future__ import annotations

import base64
import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.diffusion.engine import FakeEngine
from backend.diffusion.main import create_app


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(FakeEngine(), api_key=""))


def _image(body: dict) -> Image.Image:
    return Image.open(io.BytesIO(base64.b64decode(body["image_base64"])))


def test_generates_a_png_of_the_requested_size(client):
    response = client.post(
        "/v1/images/generations",
        json={
            "prompt": "a labelled diagram of a plant cell",
            "width": 512,
            "height": 384,
            "seed": 7,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mime_type"] == "image/png" and body["seed"] == 7 and body["steps"] == 4
    assert _image(body).size == (512, 384)


def test_the_same_seed_gives_the_same_image(client):
    request = {
        "prompt": "mitochondria, flat illustration",
        "seed": 42,
        "width": 256,
        "height": 256,
    }
    first = client.post("/v1/images/generations", json=request).json()
    second = client.post("/v1/images/generations", json=request).json()
    assert first["image_base64"] == second["image_base64"]


@pytest.mark.parametrize(
    "change", [{"width": 500}, {"steps": 0}, {"prompt": "x"}, {"guidance": 30}]
)
def test_invalid_requests_are_rejected(client, change):
    request = {"prompt": "a cell", **change}
    assert client.post("/v1/images/generations", json=request).status_code == 422


def test_a_configured_key_is_required():
    client = TestClient(create_app(FakeEngine(), api_key="secret"))
    request = {"prompt": "a cell", "width": 256, "height": 256}
    assert client.post("/v1/images/generations", json=request).status_code == 401
    ok = client.post(
        "/v1/images/generations",
        json=request,
        headers={"Authorization": "Bearer secret"},
    )
    assert ok.status_code == 200


def test_readiness_reports_the_model(client):
    assert client.get("/ready").json() == {
        "status": "ok",
        "model": "fake-gradient",
        "device": "cpu",
        "loaded": True,
        "error": None,
    }
