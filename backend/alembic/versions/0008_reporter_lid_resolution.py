"""M5.1: LID to real phone resolution columns on reporters

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-30

Adds nullable resolution columns to ``reporters`` (resolved_jid,
resolved_phone, resolved_at, resolve_error). WhatsApp often hands the system
a temporary ``@lid`` id instead of the real ``@c.us`` phone; the worker
resolves these through the WAHA contacts API and stores the result here.
All existing rows are preserved; no destructive change.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0008"
down_revision: Union[str, None] = "0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("reporters", sa.Column("resolved_jid", sa.String(length=255), nullable=True))
    op.add_column("reporters", sa.Column("resolved_phone", sa.String(length=32), nullable=True))
    op.add_column("reporters", sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("reporters", sa.Column("resolve_error", sa.String(length=255), nullable=True))


def downgrade() -> None:
    op.drop_column("reporters", "resolve_error")
    op.drop_column("reporters", "resolved_at")
    op.drop_column("reporters", "resolved_phone")
    op.drop_column("reporters", "resolved_jid")
