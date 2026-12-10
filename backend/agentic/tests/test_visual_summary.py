"""Visual summaries: key points from the course, an illustration from the diffusion service."""

from __future__ import annotations

import base64
import io

import httpx
import pytest
from PIL import Image

from tutor_agentic.assets import AssetRegistry
from tutor_agentic.config import Settings
from tutor_agentic.errors import AdapterRejected, AdapterUnavailable
from tutor_agentic.integrations.diffusion import (
    CloudflareImageClient,
    FallbackImageGenerator,
    HttpDiffusionClient,
    Illustration,
)
from tutor_agentic.routing.router import IntentRouter
from tutor_agentic.schemas.common import (
    AccessibilityPreferences,
    ColorVisionDeficiency,
    PresentationFormat,
)
from tutor_agentic.schemas.content import VisualKeyPoint, VisualSummaryContent
from tutor_agentic.schemas.requests import ExperienceRequest
from tutor_agentic.visual import compose


def _png(color=(10, 120, 60), size=(64, 64)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


CONTENT = VisualSummaryContent(
    title="La photosynthèse",
    key_points=[
        VisualKeyPoint(
            label="Chloroplastes", detail="La photosynthèse a lieu dans les chloroplastes."
        ),
        VisualKeyPoint(label="Lumière", detail="L'énergie lumineuse devient énergie chimique."),
        VisualKeyPoint(label="Produits", detail="Elle produit du glucose et du dioxygène."),
    ],
    image_prompt="a green leaf cut open showing chloroplasts under sunlight",
    alt_text="Une feuille verte coupée montre ses chloroplastes sous le soleil.",
)


class FakeGenerator:
    def __init__(self, fail: Exception | None = None) -> None:
        self.calls: list[tuple[str, int | None]] = []
        self._fail = fail

    async def illustrate(
        self, prompt: str, *, seed: int | None = None, audience: str = "teen"
    ) -> Illustration:
        self.calls.append((prompt, seed))
        if self._fail:
            raise self._fail
        return Illustration(png=_png(), model="sd-turbo", seed=seed or 0, steps=4, elapsed_ms=900)


# --- the picture -----------------------------------------------------------------------------


def test_the_picture_frames_the_illustration_with_the_key_points():
    picture = Image.open(io.BytesIO(compose(CONTENT, _png(), credit="IA (sd-turbo)")))
    assert picture.size == (1280, 720)
    assert picture.getpixel((300, 400)) == (10, 120, 60)  # the illustration, scaled in its box
    assert picture.getpixel((20, 20)) != (255, 255, 255)  # the title band


def test_without_illustration_the_picture_is_still_drawn():
    picture = Image.open(io.BytesIO(compose(CONTENT, None)))
    assert picture.size == (1280, 720)
    # right-to-left scripts: no text drawn (Pillow does not shape it), the page carries it
    assert Image.open(io.BytesIO(compose(CONTENT, _png(), language="ar"))).size == (1280, 720)


# --- asking for it ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "message",
    [
        "Fais-moi une image résumée du chapitre",
        "Une infographie sur la méiose",
        "Un résumé visuel de la photosynthèse",
        "make a visual summary of mitosis",
    ],
)
async def test_visual_summaries_are_recognised(message):
    from tutor_agentic.routing.intents import Intent

    decision = await IntentRouter().decide(message, None)
    assert decision.intent is Intent.VISUAL_SUMMARY


async def test_a_plain_summary_stays_an_explanation():
    from tutor_agentic.routing.intents import Intent

    decision = await IntentRouter().decide("Résume le chapitre 2", None)
    assert decision.intent is Intent.EXPLAIN


# --- in the workflow ------------------------------------------------------------------------


@pytest.fixture
def visual_service(make_service, settings: Settings, tmp_path):
    def factory(generator):
        return make_service(
            settings.model_copy(update={"images_dir": tmp_path / "images"}),
            image_generator=generator,
            assets=AssetRegistry(),
        )

    return factory


def _request() -> ExperienceRequest:
    return ExperienceRequest(
        message="La photosynthèse",
        course_id="demo-bio-101",
        requested_format=PresentationFormat.VISUAL_SUMMARY,
    )


async def test_the_summary_picture_comes_first_then_the_key_points_as_text(visual_service, student):
    generator = FakeGenerator()
    response = await visual_service(generator).create_experience(student, _request())
    blocks = [b.type for b in response.ui.blocks]
    assert blocks[:3] == ["image", "heading", "bullet_list"]
    image = response.ui.blocks[0]
    assert image.alt_text and image.long_description
    (prompt, seed), *_ = generator.calls
    assert prompt and seed is not None  # the generated image_prompt, with a stable seed
    again = FakeGenerator()
    await visual_service(again).create_experience(student, _request())
    assert again.calls[0][1] == seed  # same prompt, same picture


async def test_without_the_diffusion_service_the_summary_still_arrives(visual_service, student):
    failing = FakeGenerator(fail=AdapterUnavailable("diffusion", "illustrate", "down"))
    response = await visual_service(failing).create_experience(student, _request())
    assert response.ui.blocks[0].type == "image"
    assert "illustration_unavailable" in response.ui.meta.warnings

    unconfigured = await visual_service(None).create_experience(student, _request())
    assert unconfigured.ui.blocks[0].type == "image"
    assert "illustration_unavailable" not in unconfigured.ui.meta.warnings


async def test_the_illustration_is_colour_adapted_for_a_declared_colour_vision(
    visual_service, student, monkeypatch
):
    seen = []

    def spy(png, deficiency):
        seen.append(deficiency)
        return png

    monkeypatch.setattr("tutor_agentic.graph.nodes.adapt_png", spy)
    request = _request().model_copy(
        update={"preferences": AccessibilityPreferences(color_vision=ColorVisionDeficiency.PROTANOPIA)}
    )
    response = await visual_service(FakeGenerator()).create_experience(student, request)
    assert response.ui.blocks[0].type == "image"
    assert seen == [ColorVisionDeficiency.PROTANOPIA]


def test_adapt_png_changes_reds_and_keeps_the_picture_valid():
    from tutor_agentic.inclusion import adapt_png

    red = _png((200, 40, 30))
    adapted = adapt_png(red, ColorVisionDeficiency.PROTANOPIA)
    assert adapted != red
    assert Image.open(io.BytesIO(adapted)).size == (64, 64)
    assert adapt_png(red, ColorVisionDeficiency.NONE) == red


# --- the HTTP client -------------------------------------------------------------------------


def _client(handler) -> HttpDiffusionClient:
    transport = httpx.MockTransport(handler)
    http = httpx.AsyncClient(transport=transport, base_url="http://diffusion:8002")
    return HttpDiffusionClient("http://diffusion:8002", timeout_s=5, steps=2, client=http)


async def test_the_client_sends_the_prompt_with_the_lesson_style():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(__import__("json").loads(request.content))
        body = {"image_base64": base64.b64encode(_png()).decode(), "model": "sd-turbo",
                "seed": 7, "steps": 2, "elapsed_ms": 812}  # fmt: skip
        return httpx.Response(200, json=body)

    illustration = await _client(handler).illustrate("a plant cell", seed=7)
    assert illustration.png.startswith(b"\x89PNG") and illustration.model == "sd-turbo"
    assert seen["prompt"].startswith("a plant cell, clean flat educational illustration")
    assert "text" in seen["negative_prompt"] and seen["steps"] == 2 and seen["seed"] == 7


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (httpx.Response(503, json={"detail": "busy"}), AdapterUnavailable),
        (httpx.Response(422, json={"detail": "bad"}), AdapterRejected),
        (httpx.Response(200, json={"image_base64": "bm90IGEgcG5n"}), AdapterUnavailable),
    ],
)
async def test_the_client_reports_failures(response, error):
    with pytest.raises(error):
        await _client(lambda _: response).illustrate("a plant cell")


# --- the hosted model (Cloudflare Workers AI) and its fallback ---------------------------------


def _jpeg(color=(200, 80, 120)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (32, 32), color).save(buffer, format="JPEG")
    return buffer.getvalue()


def _hosted(handler) -> CloudflareImageClient:
    http = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://cf.test/accounts/acc/ai/run"
    )
    return CloudflareImageClient(
        "acc", "token", model="@cf/black-forest-labs/flux-2-klein-4b", size=768, timeout_s=5,
        client=http,
    )  # fmt: skip


async def test_the_hosted_model_gets_the_lesson_prompt_and_returns_a_png():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["form"] = request.content.decode()
        body = {"result": {"image": base64.b64encode(_jpeg()).decode()}, "success": True}
        return httpx.Response(200, json=body)

    illustration = await _hosted(handler).illustrate("a large round egg cell", seed=7)
    # its JPEG is stored as PNG, like every other picture of the platform
    assert illustration.png.startswith(b"\x89PNG") and illustration.model == "flux-2-klein-4b"
    assert seen["path"].endswith("/@cf/black-forest-labs/flux-2-klein-4b")
    form = seen["form"]
    assert "a large round egg cell, clean flat educational illustration" in form
    assert 'name="width"\r\n\r\n768' in form and 'name="seed"\r\n\r\n7' in form


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (httpx.Response(429, json={"errors": [{"code": 4006}]}), AdapterUnavailable),  # quota
        (httpx.Response(503, json={}), AdapterUnavailable),
        (httpx.Response(400, json={"errors": [{"code": 8007}]}), AdapterRejected),  # its filter
        (httpx.Response(200, json={"result": {"image": "bm90IGFuIGltYWdl"}}), AdapterUnavailable),
    ],
)
async def test_the_hosted_model_reports_failures(response, error):
    with pytest.raises(error):
        await _hosted(lambda _: response).illustrate("a plant cell")


class _Painter:
    def __init__(self, model: str, error: Exception | None = None) -> None:
        self.model, self.error, self.calls = model, error, []

    async def illustrate(self, prompt, *, seed=None, audience="teen"):
        self.calls.append((prompt, seed, audience))
        if self.error is not None:
            raise self.error
        return Illustration(png=_png(), model=self.model, seed=seed or 0, steps=1, elapsed_ms=1)


async def test_the_local_service_paints_only_what_the_hosted_model_cannot():
    hosted, local = _Painter("flux"), _Painter("sd-turbo")
    assert (await FallbackImageGenerator(hosted, local).illustrate("a cell", seed=3)).model == "flux"
    assert local.calls == []

    spent = _Painter("flux", AdapterUnavailable("diffusion", "illustrate", "HTTP 429"))
    picture = await FallbackImageGenerator(spent, local).illustrate("a cell", seed=3, audience="child")
    assert picture.model == "sd-turbo" and local.calls == [("a cell", 3, "child")]


def test_the_hosted_model_is_used_when_configured_with_the_local_service_behind_it():
    from tutor_agentic.integrations.registry import _image_generator

    local_only = Settings(_env_file=None, diffusion_service_url="http://diffusion:8002")
    assert isinstance(_image_generator(local_only, None), HttpDiffusionClient)
    hosted = {"cloudflare_account_id": "acc", "cloudflare_api_token": "token"}
    assert isinstance(_image_generator(Settings(_env_file=None, **hosted), None), CloudflareImageClient)
    both = Settings(_env_file=None, diffusion_service_url="http://diffusion:8002", **hosted)
    assert isinstance(_image_generator(both, None), FallbackImageGenerator)
    assert _image_generator(Settings(_env_file=None), None) is None
