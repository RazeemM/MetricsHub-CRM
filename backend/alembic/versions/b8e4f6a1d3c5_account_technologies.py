"""Observability platforms per account: website check state and findings

Every existing account starts as waiting for a check: that is the one initial run, done by the API in the background
after the upgrade.

Revision ID: b8e4f6a1d3c5
Revises: a7d3e5f9c2b4
"""
import sqlalchemy as sa
from alembic import op

revision = "b8e4f6a1d3c5"
down_revision = "a7d3e5f9c2b4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("accounts", sa.Column("tech_check_pending", sa.Boolean(), server_default=sa.true(), nullable=False))
    op.add_column("accounts", sa.Column("tech_checked_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("accounts", sa.Column("tech_check_url", sa.String(length=500), nullable=True))
    op.add_column("accounts", sa.Column("tech_check_note", sa.String(length=255), nullable=True))
    op.create_index("ix_accounts_tech_check_pending", "accounts", ["tech_check_pending"])
    op.create_table(
        "account_technologies",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("technology", sa.String(length=40), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("url", sa.String(length=500), nullable=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("account_id", "technology", "source"),
    )
    op.create_index("ix_account_technologies_account_id", "account_technologies", ["account_id"])
    op.create_index("ix_account_technologies_technology", "account_technologies", ["technology"])


def downgrade() -> None:
    op.drop_table("account_technologies")
    op.drop_index("ix_accounts_tech_check_pending", table_name="accounts")
    for col in ("tech_check_note", "tech_check_url", "tech_checked_at", "tech_check_pending"):
        op.drop_column("accounts", col)
