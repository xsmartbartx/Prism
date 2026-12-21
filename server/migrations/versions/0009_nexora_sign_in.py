"""sign-in with a NEXORA account

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-21 14:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import server.db.models

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("nexora_user_id", sa.String(length=64), nullable=True))
    op.create_index("ix_users_nexora_user_id", "users", ["nexora_user_id"], unique=True)
    op.create_table(
        "nexora_sign_ins",
        sa.Column("jti", sa.String(length=100), nullable=False),
        sa.Column("expires_at", server.db.models.UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("jti"),
    )
    op.create_index("ix_nexora_sign_ins_expires_at", "nexora_sign_ins", ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_nexora_sign_ins_expires_at", table_name="nexora_sign_ins")
    op.drop_table("nexora_sign_ins")
    op.drop_index("ix_users_nexora_user_id", table_name="users")
    with op.batch_alter_table("users") as batch:
        batch.drop_column("nexora_user_id")
