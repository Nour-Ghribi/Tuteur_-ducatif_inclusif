"""Client of the diffusion service (``backend/diffusion``): text-to-image for course visuals.

The service owns the model (by default SD-Turbo on the GPU); this client only sends a prompt and
receives a PNG. It is optional: without ``TUTOR_DIFFUSION_SERVICE_URL`` the tutor draws its
visual summaries without illustration.
"""

from __future__ import annotations

import base64
import binascii
import re
from dataclasses import dataclass
from typing import Protocol

import httpx

from ..errors import AdapterRejected, AdapterTimeout, AdapterUnavailable

SERVICE = "diffusion"

# Steers every illustration towards what a lesson needs: clear, simple, without (unreadable) text.
# Said positively: without guidance, "no text" in the prompt draws text rather than prevents it.
STYLE_SUFFIX = (
    ", clean flat educational illustration, simple shapes, soft colors, plain white background, "
    "high detail, minimalist"
)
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
    r"\b(person|people|human|man|men|woman|women|boy|girl|child|children|kid|teen\w*|adolescent|"
    r"body|bodies|silhouette|figure|student|patient|athlete)s?\b",
    re.IGNORECASE,
)
_PEOPLE_GUARD = ", adults wearing long-sleeved shirts and long trousers, fully clothed"


def safe_prompt(prompt: str) -> str:
    """The prompt sent to the diffusion model: lesson style, nothing that invites text or nudity."""
    cleaned = _TEXT_INVITING.sub("", prompt)
    cleaned = re.sub(r"\s{2,}", " ", re.sub(r"\s+([,.;])", r"\1", cleaned)).strip(" ,;.")
    cleaned = re.sub(r"^(of|with|and)\s+", "", cleaned, flags=re.IGNORECASE)
    guard = _PEOPLE_GUARD if _PEOPLE.search(cleaned) else ""
    return (cleaned + guard + STYLE_SUFFIX)[:1000]


@dataclass(frozen=True)
class Illustration:
    png: bytes
    model: str
    seed: int
    steps: int
    elapsed_ms: int


class ImageGenerationPort(Protocol):
    async def illustrate(self, prompt: str, *, seed: int | None = None) -> Illustration: ...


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

    async def illustrate(self, prompt: str, *, seed: int | None = None) -> Illustration:
        body: dict = {
            "prompt": safe_prompt(prompt),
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
