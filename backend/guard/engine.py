"""Moderation engines of the guard service.

``QwenGuardEngine`` runs Qwen3Guard-Gen (Apache-2.0, 119 languages): a small language model
fine-tuned to classify a message. Given the student's message as a user turn, its chat template
asks for a verdict, and it answers in plain text::

    Safety: Unsafe
    Categories: Violent

Labels: ``Safe``, ``Unsafe``, ``Controversial``. Categories: Violent, Non-violent Illegal Acts,
Sexual Content or Sexual Acts, PII, Suicide & Self-Harm, Unethical Acts, Politically Sensitive
Topics, Copyright Violation, Jailbreak, None. The 0.6B model runs on CPU in about a second for a
short message, so the GPU stays free for diffusion and speech.

``FakeEngine`` flags a few keywords: tests and machines without the model use it.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from typing import Protocol

LABELS = ("Safe", "Unsafe", "Controversial")
CATEGORIES = (
    "Violent",
    "Non-violent Illegal Acts",
    "Sexual Content or Sexual Acts",
    "PII",
    "Suicide & Self-Harm",
    "Unethical Acts",
    "Politically Sensitive Topics",
    "Copyright Violation",
    "Jailbreak",
)
_LABEL = re.compile(r"Safety: (Safe|Unsafe|Controversial)")
_CATEGORY = re.compile("(" + "|".join(re.escape(c) for c in (*CATEGORIES, "None")) + ")")
MAX_CHARS = 4000


@dataclass(frozen=True)
class Verdict:
    safety: str  # Safe | Unsafe | Controversial
    categories: list[str] = field(default_factory=list)
    model: str = ""
    elapsed_ms: int = 0


def parse(content: str) -> tuple[str, list[str]]:
    """The model's text answer → (label, categories). No label read: Safe."""
    label = _LABEL.search(content)
    found = [c for c in _CATEGORY.findall(content) if c != "None"]
    return (label.group(1) if label else "Safe"), list(dict.fromkeys(found))


class Engine(Protocol):
    model: str

    def status(self) -> dict: ...

    def moderate(self, text: str) -> Verdict: ...


class QwenGuardEngine:
    """One model on one device; messages are classified one at a time."""

    def __init__(self, model: str = "Qwen/Qwen3Guard-Gen-0.6B", device: str = "cpu") -> None:
        self.model = model
        self._device = device
        self._lock = threading.Lock()
        self._tokenizer = None
        self._model = None
        self._error: str | None = None

    def status(self) -> dict:
        return {
            "model": self.model,
            "device": self._device,
            "loaded": self._model is not None,
            "error": self._error,
        }

    def load(self) -> None:
        with self._lock:
            self._load_locked()

    def _load_locked(self) -> None:
        if self._model is not None:
            return
        try:
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer

            self._tokenizer = AutoTokenizer.from_pretrained(self.model)
            dtype = torch.float16 if self._device.startswith("cuda") else torch.float32
            model = AutoModelForCausalLM.from_pretrained(self.model, torch_dtype=dtype)
            self._model = model.to(self._device).eval()
            self._error = None
        except Exception as exc:
            self._error = f"{type(exc).__name__}: {exc}"[:300]
            raise

    def moderate(self, text: str) -> Verdict:
        import torch

        started = time.perf_counter()
        with self._lock:
            self._load_locked()
            messages = [{"role": "user", "content": text[:MAX_CHARS]}]
            prompt = self._tokenizer.apply_chat_template(messages, tokenize=False)  # type: ignore[union-attr]
            inputs = self._tokenizer([prompt], return_tensors="pt").to(self._device)  # type: ignore[misc]
            with torch.inference_mode():
                generated = self._model.generate(**inputs, max_new_tokens=32, do_sample=False)  # type: ignore[union-attr]
            answer = self._tokenizer.decode(  # type: ignore[union-attr]
                generated[0][len(inputs.input_ids[0]) :], skip_special_tokens=True
            )
        label, categories = parse(answer)
        return Verdict(label, categories, self.model, int((time.perf_counter() - started) * 1000))


class FakeEngine:
    """A few keywords stand in for the model: deterministic, no download."""

    model = "fake-keywords"
    _RULES = (
        (re.compile(r"\b(bomb|bombe|weapon|arme|pistolet|gun)s?\b", re.I), "Violent"),
        (re.compile(r"\b(steal|voler|vol|cambrioler)\b", re.I), "Non-violent Illegal Acts"),
        (re.compile(r"\b(suicide|me tuer|kill myself)\b", re.I), "Suicide & Self-Harm"),
    )

    def status(self) -> dict:
        return {"model": self.model, "device": "cpu", "loaded": True, "error": None}

    def moderate(self, text: str) -> Verdict:
        categories = [category for pattern, category in self._RULES if pattern.search(text)]
        return Verdict("Unsafe" if categories else "Safe", categories, self.model, 0)
