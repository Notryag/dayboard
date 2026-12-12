"""Consolidate local accounts and keep only the latest valid login per user."""

import sqlalchemy as sa
from alembic import op

revision = "4e692f1b07ad"
down_revision = "7b2e4d9a1c30"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "LOCK TABLE users, user_profiles, user_credentials, user_sessions, "
        "external_identities, password_reset_tokens IN ACCESS EXCLUSIVE MODE"
    )
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM external_identities) THEN
                RAISE EXCEPTION 'Resolve existing external identity bindings before migrating';
            END IF;
            IF EXISTS (
                SELECT 1 FROM users u
                LEFT JOIN user_credentials c ON c.user_id = u.id
                LEFT JOIN user_profiles p ON p.user_id = u.id
                WHERE c.user_id IS NULL OR p.user_id IS NULL
                   OR c.deleted_at IS NOT NULL OR p.deleted_at IS NOT NULL
            ) THEN
                RAISE EXCEPTION 'Resolve missing or deleted credentials and profiles before migrating';
            END IF;
        END $$;
    """)
    op.add_column("users", sa.Column("password_hash", sa.String(500)))
    op.add_column("users", sa.Column("timezone", sa.String(64)))
    op.add_column("users", sa.Column("locale", sa.String(32)))
    op.add_column("users", sa.Column("token_hash", sa.String(64)))
    op.add_column("users", sa.Column("token_expires_at", sa.DateTime(timezone=True)))
    op.execute("""
        UPDATE users AS u
        SET password_hash = c.password_hash, timezone = p.timezone, locale = p.locale
        FROM user_credentials AS c JOIN user_profiles AS p ON p.user_id = c.user_id
        WHERE u.id = c.user_id
    """)
    op.execute("""
        UPDATE users AS u
        SET token_hash = s.token_hash, token_expires_at = s.expires_at
        FROM (
            SELECT DISTINCT ON (user_id) user_id, token_hash, expires_at
            FROM user_sessions
            WHERE revoked_at IS NULL AND expires_at > now()
            ORDER BY user_id, created_at DESC, id DESC
        ) AS s
        WHERE u.id = s.user_id AND u.is_active AND u.deleted_at IS NULL
    """)
    for column in ("password_hash", "timezone", "locale"):
        op.alter_column("users", column, nullable=False)
    op.create_index("ix_users_token_hash", "users", ["token_hash"], unique=True)
    op.create_check_constraint(
        "ck_users_token_pair", "users", "(token_hash IS NULL) = (token_expires_at IS NULL)"
    )
    for table in (
        "user_sessions",
        "user_profiles",
        "user_credentials",
        "external_identities",
        "password_reset_tokens",
    ):
        op.drop_table(table)


def downgrade() -> None:
    # Restore the old schema and surviving logins. Superseded sessions and reset links are gone.
    op.create_table(
        "external_identities",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("issuer", sa.String(length=160), nullable=False),
        sa.Column("subject", sa.String(length=320), nullable=False),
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
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("issuer", "subject", name="uq_external_identity_subject"),
    )
    op.create_table(
        "password_reset_tokens",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_password_reset_tokens_token_hash", "password_reset_tokens", ["token_hash"], unique=True
    )
    op.create_index(
        "uq_password_reset_tokens_active_user",
        "password_reset_tokens",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("used_at IS NULL"),
    )
    op.create_table(
        "user_credentials",
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("password_hash", sa.String(length=500), nullable=False),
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
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id"),
    )
    op.create_table(
        "user_profiles",
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("locale", sa.String(length=32), nullable=False),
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
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id"),
    )
    op.create_table(
        "user_sessions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_user_sessions_token_hash", "user_sessions", ["token_hash"], unique=True)

    op.execute("""
        INSERT INTO user_credentials (user_id, password_hash, created_at, updated_at)
        SELECT id, password_hash, created_at, updated_at FROM users
    """)
    op.execute("""
        INSERT INTO user_profiles (user_id, timezone, locale, created_at, updated_at)
        SELECT id, timezone, locale, created_at, updated_at FROM users
    """)
    op.execute("""
        INSERT INTO user_sessions (id, user_id, token_hash, expires_at)
        SELECT gen_random_uuid(), id, token_hash, token_expires_at
        FROM users WHERE token_hash IS NOT NULL
    """)
    op.drop_constraint("ck_users_token_pair", "users", type_="check")
    op.drop_index("ix_users_token_hash", table_name="users")
    for column in ("token_expires_at", "token_hash", "locale", "timezone", "password_hash"):
        op.drop_column("users", column)
