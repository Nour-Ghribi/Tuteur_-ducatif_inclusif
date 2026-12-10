"""Runtime configuration, loaded from ``TUTOR_*`` environment variables."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AnyHttpUrl, BaseModel, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_DATABASE_URL = "sqlite:///data/tutor.sqlite3"

Environment = Literal["development", "test", "staging", "production"]


class DevIdentity(BaseModel):
    """Pseudonymous identity bound to a development token. Never a real person."""

    subject_ref: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")
    role: Literal["student", "teacher", "parent", "supervisor"]
    class_ids: list[str] = Field(default_factory=list, max_length=50)
    # For parent/supervisor: which students they are authorized to access
    supervised_student_refs: list[str] = Field(default_factory=list, max_length=50)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="TUTOR_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    environment: Environment = "development"
    allow_mocks: bool = True

    # mock: simulated services | tuteur: in-process GenAI+RAG module | http: teammate services by URL
    genai_backend: Literal["mock", "tuteur", "http"] = "mock"
    images_dir: Path = Path("data/images")
    adapted_images_dir: Path = Path("data/images_adapted")
    # Course documents uploaded by teachers and files students attach to a conversation
    course_files_dir: Path = Path("data/course_files")
    course_max_file_mb: int = Field(25, ge=1, le=200)
    attachment_max_file_mb: int = Field(10, ge=1, le=100)
    vision_model: str = ""
    vision_base_url: str = ""
    vision_api_key: SecretStr | None = None

    rag_service_url: AnyHttpUrl | None = None
    genai_service_url: AnyHttpUrl | None = None
    rl_service_url: AnyHttpUrl | None = None
    # Expose policy version, per-action scores and fallback reason to the client (teacher/dev).
    rl_diagnostics: bool = False
    learning_records_service_url: AnyHttpUrl | None = None
    inclusion_service_url: AnyHttpUrl | None = None
    service_api_key: SecretStr | None = None

    adapter_timeout_s: float = Field(8.0, gt=0, le=60)
    adapter_max_retries: int = Field(2, ge=0, le=5)
    adapter_backoff_s: float = Field(0.25, ge=0, le=5)
    genai_timeout_s: float = Field(
        60.0, gt=0, le=300
    )  # in-process LLM calls are slower than HTTP hops
    graph_timeout_s: float = Field(90.0, gt=0, le=300)
    max_generation_attempts: int = Field(2, ge=1, le=4)
    rag_top_k: int = Field(5, ge=1, le=20)

    intent_classifier_enabled: bool = False
    intent_classifier_min_confidence: float = Field(0.6, ge=0, le=1)

    issued_item_ttl_s: int = Field(3600, ge=60, le=86_400)
    profile_db_path: Path | None = None   # SQLite path for student profiles; None = in-memory
    ledger_db_path: Path | None = None    # SQLite path for RL ledger + engagement; None = disabled

    # TTS — text-to-speech for audio + karaoke (optional)
    # Set tts_model to enable; leave empty to disable audio generation.
    # Compatible: OpenAI TTS (tts-1), Kokoro (kokoro), any /v1/audio/speech endpoint.
    tts_model: str = ""
    tts_voice: str = "alloy"
    tts_base_url: str = ""
    tts_api_key: SecretStr | None = None
    tts_speed: float = Field(1.0, ge=0.5, le=2.0)
    tts_timeout_s: float = Field(30.0, gt=0, le=120)

    # Video summary generation (optional — requires Pillow + moviepy)
    # Set video_enabled=true to generate a short video after explanations.
    video_enabled: bool = False
    video_max_slides: int = Field(12, ge=2, le=20)
    # The explanatory video as one MP4: past this, the lesson is sent with its scene player
    # (the whole request must fit in graph_timeout_s).
    video_render_timeout_s: float = Field(45.0, gt=0, le=240)

    # Diffusion service (backend/diffusion): text-to-image for visual summaries. Unset: the
    # summary picture is drawn without illustration (title and key points only).
    diffusion_service_url: AnyHttpUrl | None = None
    diffusion_timeout_s: float = Field(120.0, gt=0, le=600)  # first call may load the model
    diffusion_steps: int | None = Field(None, ge=1, le=50)  # None: the service's default

    # Hosted images (Cloudflare Workers AI, FLUX.2 klein): far better pictures than the local
    # SD-Turbo, free within the account's daily allocation. Set both to use it; the local
    # diffusion service above, when set, then only paints what the hosted model refuses or misses
    # (daily quota spent, network down).
    cloudflare_account_id: str = ""
    cloudflare_api_token: SecretStr | None = None
    cloudflare_image_model: str = "@cf/black-forest-labs/flux-2-klein-4b"
    cloudflare_image_size: int = Field(768, ge=256, le=1024, multiple_of=64)
    cloudflare_timeout_s: float = Field(60.0, gt=0, le=300)

    # Speech service (backend/speech): read-aloud with real word timings (karaoke). Takes
    # precedence over tts_model; unset with tts_model unset: no audio.
    speech_service_url: AnyHttpUrl | None = None
    speech_timeout_s: float = Field(180.0, gt=0, le=600)  # long texts, first call loads models

    # Guard service (backend/guard, Qwen3Guard): screens each student message before the tutor
    # answers. Unset: only the built-in distress phrases are checked. The guard being down never
    # blocks a lesson (fail-open, logged).
    guard_service_url: AnyHttpUrl | None = None
    guard_timeout_s: float = Field(20.0, gt=0, le=120)  # sent with service_api_key, like the others
    # Shown to a student in distress, e.g. a national child helpline. Unset: no number is shown.
    safety_helpline: str | None = Field(None, max_length=200)

    # Accounts, sessions and conversation memory. SQLite locally, PostgreSQL in production
    # (e.g. postgresql+psycopg://user:password@host/tutor). Unset in development: a local SQLite
    # file; unset in test/staging: in-memory stores, no accounts (every request refused);
    # required in production.
    database_url: str | None = None
    session_ttl_hours: int = Field(168, ge=1, le=24 * 90)  # 7 days
    invitation_ttl_days: int = Field(7, ge=1, le=60)

    dev_auth_tokens: dict[str, DevIdentity] = Field(default_factory=dict)

    @property
    def is_development(self) -> bool:
        return self.environment in ("development", "test")

    @property
    def effective_database_url(self) -> str | None:
        if self.database_url:
            return self.database_url
        return DEV_DATABASE_URL if self.environment == "development" else None

    @property
    def secure_cookies(self) -> bool:
        """Session cookies are HTTPS-only outside development/test."""
        return not self.is_development

    @model_validator(mode="after")
    def _guard_unsafe_settings(self) -> Settings:
        if self.environment == "production" and self.allow_mocks:
            raise ValueError("TUTOR_ALLOW_MOCKS must be false in production")
        if self.dev_auth_tokens and not self.is_development:
            raise ValueError("TUTOR_DEV_AUTH_TOKENS is only allowed in development/test")
        if self.environment == "production" and not self.database_url:
            raise ValueError("TUTOR_DATABASE_URL is required in production")
        if any(len(token) < 24 for token in self.dev_auth_tokens):
            raise ValueError("development tokens must be at least 24 characters")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
