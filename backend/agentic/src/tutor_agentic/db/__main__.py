"""Database command line, reading ``TUTOR_DATABASE_URL`` (or the development default).

python -m tutor_agentic.db upgrade                       # apply every migration
python -m tutor_agentic.db revision -m "add x to users"  # new migration from the model diff
python -m tutor_agentic.db current                       # revision of the database
"""

from __future__ import annotations

import argparse

from alembic import command

from ..config import get_settings
from .database import alembic_config


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m tutor_agentic.db")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("upgrade")
    sub.add_parser("current")
    revision = sub.add_parser("revision")
    revision.add_argument("-m", "--message", required=True)
    args = parser.parse_args(argv)

    url = get_settings().effective_database_url
    if not url:
        parser.error("TUTOR_DATABASE_URL is not set")
    config = alembic_config(url)
    if args.command == "upgrade":
        command.upgrade(config, "head")
    elif args.command == "current":
        command.current(config, verbose=True)
    else:
        command.revision(config, message=args.message, autogenerate=True)


if __name__ == "__main__":
    main()
