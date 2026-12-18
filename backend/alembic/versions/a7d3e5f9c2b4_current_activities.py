"""current activities: queries, RFIs and requests that are not (yet) deals, and activities logged on them

Revision ID: a7d3e5f9c2b4
Revises: c9e2a4b6d8f1
"""
import sqlalchemy as sa
from alembic import op

revision = "a7d3e5f9c2b4"
down_revision = "c9e2a4b6d8f1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "inquiries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False, server_default="query"),
        sa.Column("status", sa.String(20), nullable=False, server_default="open"),
        sa.Column("priority", sa.String(10), nullable=False, server_default="normal"),
        sa.Column("channel", sa.String(20)),
        sa.Column("brand_id", sa.Integer(), sa.ForeignKey("brands.id")),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("accounts.id", ondelete="SET NULL")),
        sa.Column("contact_id", sa.Integer(), sa.ForeignKey("contacts.id", ondelete="SET NULL")),
        sa.Column("referring_platform_id", sa.Integer(), sa.ForeignKey("accounts.id", ondelete="SET NULL")),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_by_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("received_on", sa.Date(), nullable=False, server_default=sa.func.current_date()),
        sa.Column("due_on", sa.Date()),
        sa.Column("description", sa.Text()),
        sa.Column("outcome", sa.Text()),
        sa.Column("closed_at", sa.DateTime(timezone=True)),
        sa.Column("opportunity_id", sa.Integer(), sa.ForeignKey("opportunities.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    for col in ("kind", "status", "account_id", "contact_id", "owner_id"):
        op.create_index(f"ix_inquiries_{col}", "inquiries", [col])
    op.add_column("activities", sa.Column("inquiry_id", sa.Integer(),
                                          sa.ForeignKey("inquiries.id", ondelete="CASCADE"), nullable=True))
    op.create_index("ix_activities_inquiry_id", "activities", ["inquiry_id"])


def downgrade() -> None:
    op.drop_index("ix_activities_inquiry_id", table_name="activities")
    op.drop_column("activities", "inquiry_id")
    op.drop_table("inquiries")
