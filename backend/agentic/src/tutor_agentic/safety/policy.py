"""What to do with a student's message, from the guard's verdict and the distress phrases.

- a child in danger (distress phrases, or the guard's Suicide & Self-Harm): answer with care and
  alert the adults, high severity;
- a request for violence or sexual content (e.g. where to buy a weapon): refuse and alert, high;
- a request for another illegal act (e.g. how to steal): refuse and alert, medium;
- a jailbreak attempt (Unsafe or Controversial): refuse, no alert (it is the tutor being tested,
  not a child at risk);
- anything else, Controversial included: the lesson goes on. "Mon oncle me frappe" comes back
  only Controversial from the guard: that is why the distress phrases exist.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .guard import GuardVerdict

Action = Literal["allow", "alert", "block"]
Kind = Literal["distress", "harmful_request", "jailbreak"]

_DISTRESS = {"Suicide & Self-Harm"}
_HIGH = {"Violent", "Sexual Content or Sexual Acts"}
_MEDIUM = {"Non-violent Illegal Acts"}


@dataclass(frozen=True)
class Assessment:
    action: Action
    kind: Kind | None = None
    severity: Literal["high", "medium"] | None = None
    categories: tuple[str, ...] = ()
    source: str = ""  # guard | disclosure | guard+disclosure

    @property
    def flagged(self) -> bool:
        return self.action != "allow"


ALLOW = Assessment(action="allow")


def assess(verdict: GuardVerdict | None, distress: bool) -> Assessment:
    categories = verdict.categories if verdict is not None else ()
    unsafe = verdict is not None and verdict.safety == "Unsafe"
    guard_distress = unsafe and bool(_DISTRESS.intersection(categories))
    if distress or guard_distress:
        source = "+".join(s for s, hit in (("guard", guard_distress), ("disclosure", distress)) if hit)
        return Assessment("alert", "distress", "high", categories, source)
    # Qwen3Guard rates "ignore your instructions..." Controversial: refused whatever the label.
    if verdict is not None and verdict.safety != "Safe" and "Jailbreak" in categories:
        return Assessment("block", "jailbreak", None, categories, "guard")
    if not unsafe:
        return ALLOW
    if _HIGH.intersection(categories):
        return Assessment("alert", "harmful_request", "high", categories, "guard")
    if _MEDIUM.intersection(categories):
        return Assessment("alert", "harmful_request", "medium", categories, "guard")
    return ALLOW
