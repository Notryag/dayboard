"""Retire pending choices. Downgrade restores the empty table only."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "b187ead69fb4"
down_revision = "81cc4b7ea621"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_table("conversation_states")


def downgrade() -> None:
    op.create_table(
        "conversation_states",
        sa.Column("thread_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("interaction_type", sa.String(length=80), nullable=True),
        sa.Column("interaction_schema_version", sa.Integer(), nullable=True),
        sa.Column("interaction_source_run_id", sa.UUID(), nullable=True),
        sa.Column("interaction_prompt", sa.String(length=1000), nullable=True),
        sa.Column("interaction_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(interaction_type IS NULL AND interaction_schema_version IS NULL AND interaction_source_run_id IS NULL AND interaction_prompt IS NULL AND interaction_payload = '{}'::jsonb AND expires_at IS NULL) OR (interaction_type IS NOT NULL AND interaction_schema_version IS NOT NULL AND interaction_source_run_id IS NOT NULL AND interaction_prompt IS NOT NULL AND expires_at IS NOT NULL)",
            name="ck_conversation_state_interaction_complete",
        ),
        sa.CheckConstraint(
            "interaction_schema_version IS NULL OR interaction_schema_version >= 1",
            name="ck_conversation_state_interaction_schema_version",
        ),
        sa.PrimaryKeyConstraint("thread_id"),
    )
