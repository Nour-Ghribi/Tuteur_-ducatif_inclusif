"""Text-to-image for course visuals: the hosted model and the local diffusion service.

- ``CloudflareImageClient``: FLUX.2 klein on Cloudflare Workers AI (``TUTOR_CLOUDFLARE_*``),
  much better pictures, free within the account's daily allocation.
- ``HttpDiffusionClient``: the local service (``backend/diffusion``, SD-Turbo on the GPU).
- ``FallbackImageGenerator``: the hosted model first, the local service when it fails.
Both are optional: without either, the tutor draws its visuals without illustration.
"""

from __future__ import annotations

import base64
import binascii
import logging
import re
from dataclasses import dataclass
from typing import Protocol

import httpx

from ..errors import AdapterError, AdapterRejected, AdapterTimeout, AdapterUnavailable

log = logging.getLogger(__name__)

SERVICE = "diffusion"

# The drawing style follows the learner's age (school level of the profile): a young child gets a
# cheerful cartoon, a teenager a clean flat illustration, an adult a detailed scientific plate.
# Said positively: without guidance, "no text" in the prompt draws text rather than prevents it.
AUDIENCE_STYLES: dict[str, str] = {
    "child": (
        ", cute kawaii cartoon for young children, one friendly subject centered with a small "
        "smiling face, big round simple shapes, bright pastel colors, colored pencil texture, "
        "thick soft outlines, plain white background"
    ),
    "teen": (
        ", clean flat educational illustration, one isolated subject centered, simple shapes, "
        "soft colors, plain white background, high detail, minimalist"
    ),
    "adult": (
        ", realistic medical and scientific illustration plate, one isolated subject centered, "
        "ink and watercolor, fine hatching and subtle shading, precise structures, muted natural "
        "colors, plain white background"
    ),
}
STYLE_SUFFIX = AUDIENCE_STYLES["teen"]
_AUDIENCE_BY_AGE = {
    "child": "child",  # ~6-11
    "middle": "teen",
    "high": "teen",
    "university": "adult",
    "adult": "adult",
}
_AUDIENCE_BY_LEVEL = {
    "primary": "child",
    "middle": "teen",
    "high": "teen",
    "university": "adult",
    "adult_learning": "adult",
}


def audience_for(age_group: str | None, school_level: str | None = None) -> str:
    """``child`` / ``teen`` / ``adult`` from the profile's age group, else its school level."""
    if age_group in _AUDIENCE_BY_AGE:
        return _AUDIENCE_BY_AGE[age_group]
    return _AUDIENCE_BY_LEVEL.get(school_level or "", "teen")


NEGATIVE_PROMPT = (
    "text, letters, words, numbers, watermark, signature, logo, blurry, distorted, "
    "photorealistic gore, nsfw"
)


# Distilled models (SD-Turbo) run without classifier-free guidance, so NEGATIVE_PROMPT has no
# effect there: what must not appear has to be kept out of the prompt itself.
# Words that make the model draw (unreadable) text: labels, captions, chart axes...
_TEXT_INVITING = re.compile(
    r"\b(labell?ed|labels?|captions?|annotat\w*|diagrams?|schematics?|schemas?|infographics?|"
    r"charts?|graphs?|posters?|textbook|worksheet|legend|text|letters?|words?|titles?)\b[,;]?",
    re.IGNORECASE,
)
# Any person in a school illustration is an adult, fully clothed (puberty or reproduction lessons
# included): biology is shown with organs, cells and symbols, never with undressed bodies.
_PEOPLE = re.compile(
    r"\b(person|people|man|men|woman|women|boy|girl|child|children|kid|teen\w*|adolescent|"
    r"body|bodies|silhouette|student|patient|athlete)s?\b",
    re.IGNORECASE,
)
_PEOPLE_GUARD = ", adults wearing long-sleeved shirts and long trousers, fully clothed"
# Style words the text model may still write: the platform sets the style, by age
_STYLE_WORDS = re.compile(
    r"\b(clean )?flat (educational )?illustration|\bsoft colou?rs|\b(plain )?white background|"
    r"\bsimple shapes|\bcartoon( style)?|\b(photo)?realistic( style)?",
    re.IGNORECASE,
)


def safe_prompt(prompt: str, audience: str = "teen") -> str:
    """The prompt sent to the diffusion model: style for the learner's age, nothing that invites
    text or nudity."""
    cleaned = _STYLE_WORDS.sub("", _TEXT_INVITING.sub("", prompt))
    cleaned = re.sub(r"\s{2,}", " ", re.sub(r"\s+([,.;])", r"\1", cleaned)).strip(" ,;.")
    cleaned = re.sub(r"^(of|with|and)\s+", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"(,\s*)+", ", ", cleaned).strip(" ,;.")
    guard = _PEOPLE_GUARD if _PEOPLE.search(cleaned) else ""
    style = AUDIENCE_STYLES.get(audience, STYLE_SUFFIX)
    return (cleaned + guard + style)[:1000]


@dataclass(frozen=True)
class Illustration:
    png: bytes
    model: str
    seed: int
    steps: int
    elapsed_ms: int


class ImageGenerationPort(Protocol):
    async def illustrate(
        self, prompt: str, *, seed: int | None = None, audience: str = "teen"
    ) -> Illustration: ...


class HttpDiffusionClient:
    service = SERVICE

    def __init__(
        self,
        base_url: str,
        *,
        timeout_s: float,
        api_key: str | None = None,
        steps: int | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._client = client or httpx.AsyncClient(
            base_url=base_url.rstrip("/"), timeout=timeout_s, headers=headers
        )
        self._steps = steps

    async def illustrate(
        self, prompt: str, *, seed: int | None = None, audience: str = "teen"
    ) -> Illustration:
        body: dict = {
            "prompt": safe_prompt(prompt, audience),
            "negative_prompt": NEGATIVE_PROMPT,
            "width": 512,
            "height": 512,
        }
        if seed is not None:
            body["seed"] = seed
        if self._steps is not None:
            body["steps"] = self._steps
        try:
            response = await self._client.post("/v1/images/generations", json=body)
        except httpx.TimeoutException as exc:
            raise AdapterTimeout(SERVICE, "illustrate", "no image in time") from exc
        except httpx.HTTPError as exc:
            raise AdapterUnavailable(SERVICE, "illustrate", type(exc).__name__) from exc
        if 400 <= response.status_code < 500:
            raise AdapterRejected(SERVICE, "illustrate", f"HTTP {response.status_code}")
        if response.status_code != 200:
            raise AdapterUnavailable(SERVICE, "illustrate", f"HTTP {response.status_code}")
        try:
            data = response.json()
            png = base64.b64decode(data["image_base64"], validate=True)
        except (ValueError, KeyError, binascii.Error) as exc:
            raise AdapterUnavailable(SERVICE, "illustrate", "malformed response") from exc
        if not png.startswith(b"\x89PNG\r\n\x1a\n"):
            raise AdapterUnavailable(SERVICE, "illustrate", "not a PNG image")
        return Illustration(
            png=png,
            model=str(data.get("model", "")),
            seed=int(data.get("seed", 0)),
            steps=int(data.get("steps", 0)),
            elapsed_ms=int(data.get("elapsed_ms", 0)),
        )

    async def aclose(self) -> None:
        await self._client.aclose()


CLOUDFLARE_API = "https://api.cloudflare.com/client/v4"


class CloudflareImageClient:
    """Text-to-image on Cloudflare Workers AI (FLUX.2 klein by default).

    Same contract as the local service: the prompt gets the learner's age style and loses the
    words that make a model draw text, the seed keeps a scene's picture stable, a PNG comes back.
    """

    service = SERVICE

    def __init__(
        self,
        account_id: str,
        api_token: str,
        *,
        model: str,
        size: int,
        timeout_s: float,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._client = client or httpx.AsyncClient(
            base_url=f"{CLOUDFLARE_API}/accounts/{account_id}/ai/run",
            timeout=timeout_s,
            headers={"Authorization": f"Bearer {api_token}"},
        )
        self._model = model
        self._size = size

    async def illustrate(
        self, prompt: str, *, seed: int | None = None, audience: str = "teen"
    ) -> Illustration:
        fields = {
            "prompt": safe_prompt(prompt, audience),
            "width": str(self._size),
            "height": str(self._size),
        }
        if seed is not None:
            fields["seed"] = str(seed)
        try:
            # FLUX.2 models take multipart form fields (no file: (None, value) pairs)
            response = await self._client.post(
                f"/{self._model}", files={k: (None, v) for k, v in fields.items()}
            )
        except httpx.TimeoutException as exc:
            raise AdapterTimeout(SERVICE, "illustrate", "no image in time") from exc
        except httpx.HTTPError as exc:
            raise AdapterUnavailable(SERVICE, "illustrate", type(exc).__name__) from exc
        if response.status_code == 429 or response.status_code >= 500:
            # daily free allocation spent, or the platform is busy
            raise AdapterUnavailable(SERVICE, "illustrate", f"HTTP {response.status_code}")
        if response.status_code != 200:  # e.g. a prompt its safety filter refuses
            raise AdapterRejected(SERVICE, "illustrate", f"HTTP {response.status_code}")
        try:
            image = base64.b64decode(response.json()["result"]["image"], validate=True)
            png = _as_png(image)
        except (ValueError, KeyError, TypeError, binascii.Error, OSError) as exc:
            raise AdapterUnavailable(SERVICE, "illustrate", "malformed response") from exc
        return Illustration(
            png=png, model=self._model.rsplit("/", 1)[-1], seed=seed or 0, steps=0, elapsed_ms=0
        )

    async def aclose(self) -> None:
        await self._client.aclose()


def _as_png(image: bytes) -> bytes:
    """Workers AI answers in JPEG; the platform stores and serves PNG."""
    if image.startswith(b"\x89PNG\r\n\x1a\n"):
        return image
    import io

    from PIL import Image  # already needed to compose the summary pictures

    buffer = io.BytesIO()
    with Image.open(io.BytesIO(image)) as picture:
        picture.convert("RGB").save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


class FallbackImageGenerator:
    """The hosted model first; the local service paints what it refuses or cannot do."""

    service = SERVICE

    def __init__(self, primary: ImageGenerationPort, fallback: ImageGenerationPort) -> None:
        self._primary = primary
        self._fallback = fallback

    async def illustrate(
        self, prompt: str, *, seed: int | None = None, audience: str = "teen"
    ) -> Illustration:
        try:
            return await self._primary.illustrate(prompt, seed=seed, audience=audience)
        except AdapterError as exc:
            log.warning("hosted image failed (%s), local diffusion paints it", exc.code)
            return await self._fallback.illustrate(prompt, seed=seed, audience=audience)

    async def aclose(self) -> None:
        for generator in (self._primary, self._fallback):
            if hasattr(generator, "aclose"):
                await generator.aclose()
