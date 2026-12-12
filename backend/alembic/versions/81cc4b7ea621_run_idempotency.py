"""Keep submission identity on the Run that accepted the request."""

import sqlalchemy as sa
from alembic import op

revision = "81cc4b7ea621"
down_revision = "4e692f1b07ad"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("LOCK TABLE idempotency_keys, agent_runs IN ACCESS EXCLUSIVE MODE")
    op.add_column("agent_runs", sa.Column("idempotency_key", sa.String(200)))
    op.add_column("agent_runs", sa.Column("request_hash", sa.String(64)))
    op.execute("""
        UPDATE agent_runs r
        SET idempotency_key = k.key, request_hash = k.request_hash
        FROM idempotency_keys k
        WHERE r.id = k.run_id AND r.user_id = k.user_id
    """)
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM idempotency_keys k
                LEFT JOIN agent_runs r ON r.id = k.run_id AND r.user_id = k.user_id
                    AND r.idempotency_key = k.key AND r.request_hash = k.request_hash
                WHERE r.id IS NULL
            ) THEN
                RAISE EXCEPTION 'Cannot migrate orphaned or multiple idempotency keys per Run';
            END IF;
        END $$;
    """)
    op.create_check_constraint(
        "ck_agent_runs_request_identity",
        "agent_runs",
        "(idempotency_key IS NULL) = (request_hash IS NULL)",
    )
    op.create_index(
        "uq_agent_runs_user_key",
        "agent_runs",
        ["user_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )
    op.drop_table("idempotency_keys")


def downgrade() -> None:
    op.execute("LOCK TABLE agent_runs IN ACCESS EXCLUSIVE MODE")
    op.create_table(
        "idempotency_keys",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("key", sa.String(200), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("run_id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("ix_idempotency_keys_user_run", "idempotency_keys", ["run_id"])
    op.create_index(
        "uq_idempotency_keys_user_key", "idempotency_keys", ["user_id", "key"], unique=True
    )
    op.execute("""
        INSERT INTO idempotency_keys (id, user_id, key, request_hash, run_id, created_at)
        SELECT gen_random_uuid(), user_id, idempotency_key, request_hash, id, created_at
        FROM agent_runs WHERE idempotency_key IS NOT NULL
    """)
    op.drop_index("uq_agent_runs_user_key", table_name="agent_runs")
    op.drop_constraint("ck_agent_runs_request_identity", "agent_runs", type_="check")
    op.drop_column("agent_runs", "request_hash")
    op.drop_column("agent_runs", "idempotency_key")
