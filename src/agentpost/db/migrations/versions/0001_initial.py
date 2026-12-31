"""Initial AgentPost schema.

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-31
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "channels",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("slug", sa.String(length=128), nullable=False),
        sa.Column("platform", sa.String(length=32), nullable=False),
        sa.Column("adapter_mode", sa.String(length=32), nullable=False),
        sa.Column("display_name", sa.String(length=200), nullable=False),
        sa.Column("credentials_ref", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("daily_quota_limit", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("slug", name="uq_channels_slug"),
    )
    op.create_index("ix_channels_slug", "channels", ["slug"], unique=True)

    op.create_table(
        "publications",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column(
            "channel_id",
            sa.String(length=36),
            sa.ForeignKey("channels.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("content_type", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="scheduled"),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "timezone", sa.String(length=64), nullable=False, server_default="America/Bogota"
        ),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("tags", sa.JSON(), nullable=False),
        sa.Column("hashtags", sa.JSON(), nullable=False),
        sa.Column("category_id", sa.String(length=32), nullable=True),
        sa.Column("language", sa.String(length=16), nullable=False, server_default="es"),
        sa.Column("privacy", sa.String(length=32), nullable=False, server_default="public"),
        sa.Column("synthetic_content", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("made_for_kids", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("playlist_id", sa.String(length=128), nullable=True),
        sa.Column("video_source", sa.Text(), nullable=False, server_default=""),
        sa.Column("thumbnail_source", sa.Text(), nullable=True),
        sa.Column("subtitles", sa.JSON(), nullable=False),
        sa.Column("remote_video_id", sa.String(length=255), nullable=True),
        sa.Column("remote_url", sa.Text(), nullable=True),
        sa.Column("steps_completed", sa.JSON(), nullable=False),
        sa.Column("upload_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("idempotency_key", name="uq_publications_idempotency_key"),
    )
    op.create_index(
        "ix_publications_idempotency_key", "publications", ["idempotency_key"], unique=True
    )
    op.create_index("ix_publications_channel_id", "publications", ["channel_id"])
    op.create_index("ix_publications_status", "publications", ["status"])
    op.create_index("ix_publications_scheduled_at", "publications", ["scheduled_at"])
    op.create_index("ix_publications_next_retry_at", "publications", ["next_retry_at"])

    op.create_table(
        "upload_runs",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "publication_id",
            sa.String(length=36),
            sa.ForeignKey("publications.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("adapter", sa.String(length=64), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("outcome", sa.String(length=32), nullable=False),
        sa.Column("steps_completed", sa.JSON(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("quota_cost", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_index("ix_upload_runs_publication_id", "upload_runs", ["publication_id"])

    op.create_table(
        "quota_ledger",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "channel_id",
            sa.String(length=36),
            sa.ForeignKey("channels.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("day_utc", sa.String(length=10), nullable=False),
        sa.Column("units_used", sa.Integer(), nullable=False, server_default="0"),
        sa.UniqueConstraint("channel_id", "day_utc", name="uq_quota_channel_day"),
    )
    op.create_index("ix_quota_ledger_channel_id", "quota_ledger", ["channel_id"])

    op.create_table(
        "settings",
        sa.Column("key", sa.String(length=128), primary_key=True),
        sa.Column("value", sa.Text(), nullable=False, server_default=""),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("settings")
    op.drop_table("quota_ledger")
    op.drop_table("upload_runs")
    op.drop_table("publications")
    op.drop_table("channels")
