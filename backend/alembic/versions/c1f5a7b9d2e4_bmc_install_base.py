"""BMC install base: customer numbers, subscription lines, imports and the Sentry SKU catalogue

Revision ID: c1f5a7b9d2e4
Revises: b8e4f6a1d3c5
"""
import sqlalchemy as sa
from alembic import op

revision = "c1f5a7b9d2e4"
down_revision = "b8e4f6a1d3c5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "bmc_customers",
        sa.Column("csn", sa.String(40), primary_key=True),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("country", sa.String(80)),
        sa.Column("geo", sa.String(40)),
        sa.Column("industry", sa.String(120)),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_bmc_customers_account_id", "bmc_customers", ["account_id"])
    op.create_table(
        "install_base_imports",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("report_date", sa.Date(), nullable=False),
        *[sa.Column(c, sa.Integer(), nullable=False) for c in
          ("rows", "customers", "subscriptions", "created", "updated", "dropped", "accounts_created", "skus")],
        sa.Column("created_by_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_install_base_imports_report_date", "install_base_imports", ["report_date"])
    op.create_table(
        "install_base_lines",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("csn", sa.String(40), nullable=False),
        sa.Column("line_key", sa.String(160), nullable=False, unique=True),
        sa.Column("subscription_number", sa.String(40)),
        sa.Column("charge_number", sa.String(40)),
        sa.Column("product_sku", sa.String(40)),
        sa.Column("product_name", sa.String(255), nullable=False),
        sa.Column("marketing_name", sa.String(255)),
        sa.Column("rate_plan_name", sa.String(255)),
        sa.Column("product_status", sa.String(30)),
        sa.Column("family_code", sa.String(40)),
        sa.Column("revenue_type", sa.String(20)),
        sa.Column("service_type", sa.String(20)),
        sa.Column("license_type", sa.String(30)),
        sa.Column("quantity", sa.Numeric(14, 2), nullable=False),
        sa.Column("subscription_start", sa.Date()),
        sa.Column("subscription_end", sa.Date()),
        sa.Column("product_end", sa.Date()),
        sa.Column("order_date", sa.Date()),
        sa.Column("removed", sa.Boolean(), nullable=False),
        sa.Column("tier", sa.String(40)),
        sa.Column("currency", sa.String(3)),
        sa.Column("agreement_number", sa.String(40)),
        sa.Column("agreement_name", sa.String(255)),
        sa.Column("partner_hint", sa.String(120)),
        sa.Column("country", sa.String(80)),
        sa.Column("geo", sa.String(40)),
        sa.Column("industry", sa.String(120)),
        sa.Column("first_seen", sa.Date(), nullable=False),
        sa.Column("last_seen", sa.Date(), nullable=False),
        sa.Column("dropped_at", sa.Date()),
        sa.Column("renewal_opportunity_id", sa.Integer(), sa.ForeignKey("opportunities.id", ondelete="SET NULL")),
    )
    for col in ("account_id", "csn", "subscription_number", "subscription_end"):
        op.create_index(f"ix_install_base_lines_{col}", "install_base_lines", [col])
    op.create_table(
        "bmc_skus",
        sa.Column("smart_number", sa.String(40), primary_key=True),
        sa.Column("product_smart_number", sa.String(40)),
        sa.Column("product_name", sa.String(255), nullable=False),
        sa.Column("marketing_name", sa.String(255)),
        sa.Column("product_line", sa.String(40)),
        sa.Column("product_family", sa.String(60)),
        sa.Column("segment", sa.String(60)),
        sa.Column("sub_segment", sa.String(60)),
        sa.Column("status", sa.String(30)),
        sa.Column("schedule_status", sa.String(30)),
        sa.Column("obsolete_on", sa.Date()),
        sa.Column("code", sa.String(40)),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    for t in ("bmc_skus", "install_base_lines", "install_base_imports", "bmc_customers"):
        op.drop_table(t)
