"""Safety: screening of student messages (Qwen3Guard + distress phrases), alerts to the adults
who look after the student, and the parent space of the student's account."""

from .disclosure import is_distress
from .guard import GuardVerdict, HttpGuardClient, NoGuard
from .policy import ALLOW, Assessment, assess
from .service import SafetyService
from .store import AlertRecord, InMemorySafetyStore, SqlSafetyStore

__all__ = [
    "ALLOW",
    "AlertRecord",
    "Assessment",
    "GuardVerdict",
    "HttpGuardClient",
    "InMemorySafetyStore",
    "NoGuard",
    "SafetyService",
    "SqlSafetyStore",
    "assess",
    "is_distress",
]
