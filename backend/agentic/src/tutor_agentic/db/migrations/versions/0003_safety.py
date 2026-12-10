"""safety alerts and parent access

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-09 10:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

import tutor_agentic.db.models

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

_DATETIME = tutor_agentic.db.models.UTCDateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "safety_alerts",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("student_id", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("severity", sa.String(length=12), nullable=False),
        sa.Column("categories", sa.String(length=300), nullable=False),
        sa.Column("source", sa.String(length=24), nullable=False),
        sa.Column("excerpt", sa.String(length=300), nullable=False),
        sa.Column("conversation_id", sa.String(length=64), nullable=True),
        sa.Column("created_at", _DATETIME, nullable=False),
        sa.Column("teacher_seen_at", _DATETIME, nullable=True),
        sa.Column("parent_seen_at", _DATETIME, nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_safety_alerts")),
    )
    with op.batch_alter_table("safety_alerts", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_safety_alerts_student_id"), ["student_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_safety_alerts_created_at"), ["created_at"], unique=False
        )

    op.create_table(
        "parent_access",
        sa.Column("student_id", sa.String(length=64), nullable=False),
        sa.Column("pin_hash", sa.String(length=255), nullable=False),
        sa.Column("failed_attempts", sa.Integer(), nullable=False),
        sa.Column("locked_until", _DATETIME, nullable=True),
        sa.Column("updated_at", _DATETIME, nullable=False),
        sa.PrimaryKeyConstraint("student_id", name=op.f("pk_parent_access")),
    )


def downgrade() -> None:
    op.drop_table("parent_access")
    with op.batch_alter_table("safety_alerts", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_safety_alerts_created_at"))
        batch_op.drop_index(batch_op.f("ix_safety_alerts_student_id"))
    op.drop_table("safety_alerts")
