"""admin accounts, sessions, issue comments, activity timeline, assignment

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-29

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0005"
down_revision: Union[str, None] = "0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Dashboard administrators (passwords stored as bcrypt hashes only).
    op.create_table(
        "admins",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=True),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column(
            "role",
            sa.String(length=20),
            nullable=False,
            server_default=sa.text("'admin'"),
        ),
        sa.Column(
            "is_active",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint("email", name="uq_admins_email"),
    )
    op.create_index("ix_admins_role", "admins", ["role"])
    op.create_index("ix_admins_is_active", "admins", ["is_active"])

    # Server-side session records (httpOnly cookie sessions; token hashes only).
    op.create_table(
        "admin_sessions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "admin_id",
            sa.Integer(),
            sa.ForeignKey("admins.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_admin_sessions_token_hash", "admin_sessions", ["token_hash"], unique=True
    )
    op.create_index("ix_admin_sessions_expires_at", "admin_sessions", ["expires_at"])

    # Internal dashboard-only comments (never sent to WhatsApp).
    op.create_table(
        "issue_comments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "issue_id",
            sa.Integer(),
            sa.ForeignKey("issues.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "admin_id",
            sa.Integer(),
            sa.ForeignKey("admins.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("author_name", sa.String(length=200), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index("ix_issue_comments_issue_id", "issue_comments", ["issue_id"])

    # Append-only dashboard activity timeline.
    op.create_table(
        "issue_activity",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "issue_id",
            sa.Integer(),
            sa.ForeignKey("issues.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(length=30), nullable=False),
        sa.Column(
            "actor_type",
            sa.String(length=20),
            nullable=False,
            server_default=sa.text("'system'"),
        ),
        sa.Column(
            "actor_id",
            sa.Integer(),
            sa.ForeignKey("admins.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("actor_name", sa.String(length=200), nullable=True),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("detail", sa.JSON(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index("ix_issue_activity_issue_id", "issue_activity", ["issue_id"])

    # Issue assignment (FK to admins; set null when an admin is removed).
    op.add_column(
        "issues",
        sa.Column(
            "assignee_id",
            sa.Integer(),
            sa.ForeignKey("admins.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column(
        "issues",
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True),
    )

    # Backfill: derive dashboard activity rows from existing status events so
    # historical issues show a timeline immediately.
    op.execute(
        sa.text(
            """
            INSERT INTO issue_activity (issue_id, kind, actor_type, actor_name, message, detail, created_at)
            SELECT issue_id,
                   'status_changed',
                   'system',
                   actor,
                   'Status changed from ' || COALESCE(from_status, '?') || ' to ' || to_status,
                   NULL,
                   created_at
            FROM issue_status_events
            """
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM issue_activity"))
    op.drop_table("issue_activity")
    op.drop_table("issue_comments")
    op.drop_table("admin_sessions")
    op.drop_table("admins")
    op.drop_column("issues", "assigned_at")
    op.drop_column("issues", "assignee_id")
