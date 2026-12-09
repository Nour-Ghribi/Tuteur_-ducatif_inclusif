"""Text-to-image engines of the diffusion service.

``DiffusersEngine`` runs a latent diffusion model with Hugging Face ``diffusers``. The default,
``stabilityai/sd-turbo``, is Stable Diffusion 2.1 distilled by adversarial diffusion distillation
(ADD): it produces a 512×512 image in 1 to 4 denoising steps instead of 25 to 50, and fits in the
6 GB of a laptop RTX 3050 in half precision. Any text-to-image checkpoint that
``AutoPipelineForText2Image`` can load works (set ``DIFFUSION_MODEL``), e.g. SD 1.5 with an
LCM-LoRA, or SDXL-Turbo on a larger GPU.

How one image is made (what the service exposes as parameters):
  1. the prompt is encoded by the CLIP text encoder into conditioning vectors;
  2. a latent of Gaussian noise (64×64×4 for 512×512) is drawn from ``seed``;
  3. the U-Net predicts the noise to remove at each of ``steps`` timesteps, conditioned on the
     text; with ``guidance`` > 0, classifier-free guidance pushes the prediction away from the
     unconditioned (or ``negative_prompt``) one;
  4. the VAE decoder turns the denoised latent into pixels.

``FakeEngine`` draws a deterministic gradient instead: tests and machines without a GPU use it.
"""

from __future__ import annotations

import io
import threading
import time
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class ImageRequest:
    prompt: str
    negative_prompt: str | None
    width: int
    height: int
    steps: int
    guidance: float
    seed: int


@dataclass(frozen=True)
class GeneratedImage:
    png: bytes
    model: str
    seed: int
    steps: int
    elapsed_ms: int


class Engine(Protocol):
    model: str

    def status(self) -> dict: ...

    def generate(self, request: ImageRequest) -> GeneratedImage: ...


class DiffusersEngine:
    """One pipeline on one device; requests are served one at a time (a GPU does one well)."""

    def __init__(self, model: str, device: str | None = None) -> None:
        self.model = model
        self._device = device
        self._pipe = None
        self._error: str | None = None
        self._lock = threading.Lock()

    def status(self) -> dict:
        return {
            "model": self.model,
            "device": self._device,
            "loaded": self._pipe is not None,
            "error": self._error,
        }

    def load(self) -> None:
        """Downloads (first run) and loads the weights; called at startup, then lazily."""
        with self._lock:
            try:
                self._load_locked()
            except Exception as exc:
                self._error = f"{type(exc).__name__}: {exc}"
                raise

    def _load_locked(self) -> None:
        if self._pipe is not None:
            return
        import torch
        from diffusers import AutoPipelineForText2Image

        device = self._device or ("cuda" if torch.cuda.is_available() else "cpu")
        dtype = torch.float16 if device == "cuda" else torch.float32
        try:
            pipe = AutoPipelineForText2Image.from_pretrained(
                self.model,
                torch_dtype=dtype,
                variant="fp16" if dtype == torch.float16 else None,
            )
        except (OSError, ValueError):  # no fp16 variant published for this checkpoint
            pipe = AutoPipelineForText2Image.from_pretrained(
                self.model, torch_dtype=dtype
            )
        pipe = pipe.to(device)
        pipe.enable_attention_slicing()  # lower peak VRAM, needed on 6 GB cards
        pipe.set_progress_bar_config(disable=True)
        self._pipe, self._device, self._error = pipe, device, None

    def generate(self, request: ImageRequest) -> GeneratedImage:
        import torch

        with self._lock:
            try:
                self._load_locked()
            except Exception as exc:
                self._error = f"{type(exc).__name__}: {exc}"
                raise
            started = time.perf_counter()
            generator = torch.Generator(device=self._device).manual_seed(request.seed)
            image = self._pipe(
                prompt=request.prompt,
                negative_prompt=request.negative_prompt
                if request.guidance > 1
                else None,
                width=request.width,
                height=request.height,
                num_inference_steps=request.steps,
                guidance_scale=request.guidance,
                generator=generator,
            ).images[0]
            elapsed = int((time.perf_counter() - started) * 1000)
        return GeneratedImage(
            _png(image), self.model, request.seed, request.steps, elapsed
        )


class FakeEngine:
    """Deterministic stand-in: same seed and size, same picture; no model involved."""

    model = "fake-gradient"

    def status(self) -> dict:
        return {"model": self.model, "device": "cpu", "loaded": True, "error": None}

    def generate(self, request: ImageRequest) -> GeneratedImage:
        from PIL import Image

        r, g, b = (
            (request.seed * 67) % 256,
            (request.seed * 131) % 256,
            (request.seed * 197) % 256,
        )
        image = Image.new("RGB", (request.width, request.height))
        pixels = image.load()
        for y in range(request.height):
            for x in range(request.width):
                pixels[x, y] = ((r + x) % 256, (g + y) % 256, b)
        return GeneratedImage(_png(image), self.model, request.seed, request.steps, 0)


def _png(image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()
