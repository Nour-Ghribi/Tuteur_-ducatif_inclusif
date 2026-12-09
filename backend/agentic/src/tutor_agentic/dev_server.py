"""DEVELOPMENT HARNESS — not the team's application.

A minimal FastAPI app that mounts the tutor API so the frontend and the workflows can be run
locally (``python -m tutor_agentic.dev_server``). The team's real FastAPI application (``app/main.py``)
mounts the same API with ``mount_tutor_api``. It refuses to run outside development/test.

Accounts are real: sign up in the interface (http://localhost:5173). Data goes to the local
SQLite file ``data/tutor.sqlite3`` unless ``TUTOR_DATABASE_URL`` says otherwise.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api import mount_tutor_api
from .config import Settings, get_settings
from .service import TutorService

DEV_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]


def create_dev_app(settings: Settings | None = None, tutor=None) -> FastAPI:
    settings = settings or get_settings()
    if not settings.is_development:
        raise RuntimeError(
            "the development harness only runs with TUTOR_ENVIRONMENT=development|test"
        )
    service = TutorService.from_settings(settings, tutor=tutor)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        await service.aclose()

    app = FastAPI(title="tutor-agentic (dev harness)", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=DEV_ORIGINS,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "Accept", "Authorization", "X-Requested-With"],
    )
    mount_tutor_api(app, service, settings)

    @app.get("/ready")
    async def ready() -> dict:
        return service.readiness()

    return app


def main() -> None:
    import uvicorn

    uvicorn.run(create_dev_app(), host="127.0.0.1", port=8000)


if __name__ == "__main__":
    main()
