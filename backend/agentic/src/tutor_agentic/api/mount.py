"""One call to mount everything this package serves, used by the team's application and the
development harness alike::

    service = TutorService.from_settings(settings)
    mount_tutor_api(app, service, settings)          # /api/v1/...
"""

from __future__ import annotations

from fastapi import FastAPI

from ..auth import Authenticator, build_authenticator
from ..config import Settings
from ..service import TutorService
from .router import create_tutor_router, install_error_handlers


def mount_tutor_api(
    app: FastAPI, service: TutorService, settings: Settings, *, prefix: str = "/api/v1"
) -> Authenticator:
    accounts = None
    if service.database is not None:
        from ..accounts import AccountService, create_accounts_router

        accounts = AccountService(service.database, settings)
    authenticator = build_authenticator(settings, accounts)
    app.include_router(create_tutor_router(service, authenticator), prefix=prefix)
    if accounts is not None:
        app.include_router(create_accounts_router(accounts, authenticator, settings), prefix=prefix)
    if service.courses is not None:
        from ..courses.router import create_courses_router

        service.courses.purge_orphan_files()
        app.include_router(create_courses_router(service.courses, authenticator), prefix=prefix)
    from ..safety.router import create_safety_router

    app.include_router(create_safety_router(service.safety, service, authenticator), prefix=prefix)
    install_error_handlers(app)
    return authenticator
