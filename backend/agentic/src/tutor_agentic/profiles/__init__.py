"""Student profile management module."""

from .defaults import (
    SCHOOL_LEVEL_DIFFICULTY,
    SCHOOL_LEVEL_TONE,
    merge_with_request,
    needs_to_preferences,
)
from .models import (
    AgeGroup,
    CognitiveNeed,
    HearingNeed,
    MotorNeed,
    ProfileCreateRequest,
    ProfileResponse,
    ProfileUpdateRequest,
    RenderingPreferences,
    SchoolLevel,
    StudentProfile,
    VisionNeed,
)
from .router import create_profile_router
from .store import InMemoryProfileStore, ProfileStore, SQLiteProfileStore

__all__ = [
    "SCHOOL_LEVEL_DIFFICULTY",
    "SCHOOL_LEVEL_TONE",
    # models
    "AgeGroup",
    "CognitiveNeed",
    "HearingNeed",
    # store
    "InMemoryProfileStore",
    "MotorNeed",
    "ProfileCreateRequest",
    "ProfileResponse",
    "ProfileStore",
    "ProfileUpdateRequest",
    "RenderingPreferences",
    "SQLiteProfileStore",
    "SchoolLevel",
    "StudentProfile",
    "VisionNeed",
    # router
    "create_profile_router",
    "merge_with_request",
    # defaults
    "needs_to_preferences",
]
