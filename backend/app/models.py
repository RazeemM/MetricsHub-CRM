from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    event,
    func,
    inspect,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

Money = Numeric(14, 2)


class TimestampMixin:
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ExternalRefMixin:
    """Identity of a record in the system it was migrated from (e.g. Freshsales), for idempotent re-imports."""

    external_source: Mapped[str | None] = mapped_column(String(30))
    external_id: Mapped[str | None] = mapped_column(String(64))


class Brand(Base):
    __tablename__ = "brands"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    quote_prefix: Mapped[str] = mapped_column(String(16))
    default_currency: Mapped[str] = mapped_column(String(3), default="USD")
    website: Mapped[str | None] = mapped_column(String(255))


class User(TimestampMixin, Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True)
    full_name: Mapped[str] = mapped_column(String(160))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), default="sales")
    brand_id: Mapped[int | None] = mapped_column(ForeignKey("brands.id"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    sso_subject: Mapped[str | None] = mapped_column(String(255), unique=True)
    last_login_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    brand: Mapped[Brand | None] = relationship()


class Account(ExternalRefMixin, TimestampMixin, Base):
    __tablename__ = "accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), index=True)
    account_type: Mapped[str] = mapped_column(String(32), default="prospect", index=True)
    domain: Mapped[str | None] = mapped_column(String(255), index=True)
    website: Mapped[str | None] = mapped_column(String(255))
    industry: Mapped[str | None] = mapped_column(String(120))
    country: Mapped[str | None] = mapped_column(String(80))
    region: Mapped[str | None] = mapped_column(String(80))
    city: Mapped[str | None] = mapped_column(String(120))
    address: Mapped[str | None] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(String(60))
    vat_number: Mapped[str | None] = mapped_column(String(60))
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"))
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    notes: Mapped[str | None] = mapped_column(Text)
    extra: Mapped[dict] = mapped_column(JSONB, default=dict)
    # observability platforms (see technologies.py): the website is checked when this is set
    tech_check_pending: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true(), index=True)
    tech_checked_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    tech_check_url: Mapped[str | None] = mapped_column(String(500))
    tech_check_note: Mapped[str | None] = mapped_column(String(255))

    owner: Mapped[User | None] = relationship()
    parent: Mapped[Account | None] = relationship(remote_side=[id])
    contacts: Mapped[list[Contact]] = relationship(back_populates="account")


@event.listens_for(Account, "before_update")
def _recheck_on_new_website(_mapper, _conn, acc: Account) -> None:
    """A new or corrected website or domain gets checked again."""
    state = inspect(acc)
    if state.attrs.domain.history.has_changes() or state.attrs.website.history.has_changes():
        acc.tech_check_pending = True


class AccountTechnology(Base):
    """An observability platform an account uses: found on its website, or set by a user (confirmed / not used).

    Evidence from licences, deals and notes is not stored: technologies.py reads it live."""

    __tablename__ = "account_technologies"
    __table_args__ = (UniqueConstraint("account_id", "technology", "source"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    technology: Mapped[str] = mapped_column(String(40), index=True)  # a key of technologies.CATALOG
    source: Mapped[str] = mapped_column(String(16))  # website, manual
    status: Mapped[str] = mapped_column(String(16), default="detected")  # detected, confirmed, rejected
    detail: Mapped[str | None] = mapped_column(Text)  # what was seen, or the user's note
    url: Mapped[str | None] = mapped_column(String(500))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    user: Mapped[User | None] = relationship()


class Contact(ExternalRefMixin, TimestampMixin, Base):
    __tablename__ = "contacts"
    id: Mapped[int] = mapped_column(primary_key=True)
    first_name: Mapped[str | None] = mapped_column(String(120))
    last_name: Mapped[str | None] = mapped_column(String(120))
    email: Mapped[str | None] = mapped_column(String(255))
    phone: Mapped[str | None] = mapped_column(String(60))
    mobile: Mapped[str | None] = mapped_column(String(60))
    job_title: Mapped[str | None] = mapped_column(String(160))
    account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"), index=True)
    role: Mapped[str] = mapped_column(String(40), default="customer_contact")
    lifecycle: Mapped[str] = mapped_column(String(20), default="lead", index=True)
    source: Mapped[str | None] = mapped_column(String(40))
    brand_id: Mapped[int | None] = mapped_column(ForeignKey("brands.id"))
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    country: Mapped[str | None] = mapped_column(String(80))
    linkedin: Mapped[str | None] = mapped_column(String(255))
    consent_marketing: Mapped[bool] = mapped_column(Boolean, default=False)
    consent_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    unsubscribed: Mapped[bool] = mapped_column(Boolean, default=False)
    notes: Mapped[str | None] = mapped_column(Text)
    extra: Mapped[dict] = mapped_column(JSONB, default=dict)

    account: Mapped[Account | None] = relationship(back_populates="contacts")
    owner: Mapped[User | None] = relationship()
    brand: Mapped[Brand | None] = relationship()

    @property
    def full_name(self) -> str:
        return " ".join(p for p in (self.first_name, self.last_name) if p) or (self.email or "")

    @property
    def previous_emails(self) -> list[str]:
        """Addresses this person used before (e.g. @bmc.com before BMC Helix), kept by merges and reconciliations."""
        return list((self.extra or {}).get("previous_emails") or [])


Index("uq_contacts_email_lower", func.lower(Contact.email), unique=True)
Index("uq_contacts_external", Contact.external_source, Contact.external_id, unique=True)


class Product(TimestampMixin, Base):
    __tablename__ = "products"
    id: Mapped[int] = mapped_column(primary_key=True)
    brand_id: Mapped[int] = mapped_column(ForeignKey("brands.id"))
    sku: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    unit: Mapped[str] = mapped_column(String(32), default="host")
    billing_type: Mapped[str] = mapped_column(String(16), default="recurring")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    brand: Mapped[Brand] = relationship()


class PriceBook(TimestampMixin, Base):
    __tablename__ = "price_books"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    brand_id: Mapped[int | None] = mapped_column(ForeignKey("brands.id"))
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    channel: Mapped[str] = mapped_column(String(20), default="direct")
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    entries: Mapped[list[PriceBookEntry]] = relationship(back_populates="price_book", cascade="all, delete-orphan")


class PriceBookEntry(Base):
    __tablename__ = "price_book_entries"
    __table_args__ = (UniqueConstraint("price_book_id", "product_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    price_book_id: Mapped[int] = mapped_column(ForeignKey("price_books.id", ondelete="CASCADE"))
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"))
    unit_price: Mapped[Decimal] = mapped_column(Money)
    price_book: Mapped[PriceBook] = relationship(back_populates="entries")
    product: Mapped[Product] = relationship()


class Pipeline(Base):
    __tablename__ = "pipelines"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    kind: Mapped[str] = mapped_column(String(20))
    stages: Mapped[list[Stage]] = relationship(order_by="Stage.position", back_populates="pipeline")


class Stage(Base):
    __tablename__ = "stages"
    id: Mapped[int] = mapped_column(primary_key=True)
    pipeline_id: Mapped[int] = mapped_column(ForeignKey("pipelines.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(80))
    position: Mapped[int] = mapped_column(Integer)
    probability: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(10), default="open")
    pipeline: Mapped[Pipeline] = relationship(back_populates="stages")


class Opportunity(ExternalRefMixin, TimestampMixin, Base):
    __tablename__ = "opportunities"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(255))
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="RESTRICT"), index=True)
    brand_id: Mapped[int] = mapped_column(ForeignKey("brands.id"))
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    pipeline_id: Mapped[int] = mapped_column(ForeignKey("pipelines.id"))
    stage_id: Mapped[int] = mapped_column(ForeignKey("stages.id"), index=True)
    deal_type: Mapped[str] = mapped_column(String(20), default="new")
    lead_source: Mapped[str | None] = mapped_column(String(40))
    referring_platform_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"))
    partner_contact_id: Mapped[int | None] = mapped_column(ForeignKey("contacts.id", ondelete="SET NULL"))
    primary_contact_id: Mapped[int | None] = mapped_column(ForeignKey("contacts.id", ondelete="SET NULL"))
    route_to_market: Mapped[str] = mapped_column(String(20), default="direct")
    reseller_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"))
    price_book_id: Mapped[int | None] = mapped_column(ForeignKey("price_books.id", ondelete="SET NULL"))
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    expected_close_date: Mapped[dt.date | None] = mapped_column(Date)
    contract_start: Mapped[dt.date | None] = mapped_column(Date)
    contract_end: Mapped[dt.date | None] = mapped_column(Date)
    term_months: Mapped[int] = mapped_column(Integer, default=12)
    probability: Mapped[int | None] = mapped_column(Integer)  # override of stage probability
    amount_tcv: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    amount_arr: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    lost_reason: Mapped[str | None] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    next_step: Mapped[str | None] = mapped_column(String(255))
    closed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    renewed_from_id: Mapped[int | None] = mapped_column(ForeignKey("opportunities.id", ondelete="SET NULL"))

    account: Mapped[Account] = relationship(foreign_keys=[account_id])
    referring_platform: Mapped[Account | None] = relationship(foreign_keys=[referring_platform_id])
    reseller: Mapped[Account | None] = relationship(foreign_keys=[reseller_id])
    partner_contact: Mapped[Contact | None] = relationship(foreign_keys=[partner_contact_id])
    primary_contact: Mapped[Contact | None] = relationship(foreign_keys=[primary_contact_id])
    brand: Mapped[Brand] = relationship()
    owner: Mapped[User | None] = relationship()
    stage: Mapped[Stage] = relationship()
    pipeline: Mapped[Pipeline] = relationship()
    line_items: Mapped[list[LineItem]] = relationship(
        back_populates="opportunity", cascade="all, delete-orphan", order_by="LineItem.position"
    )

    @property
    def effective_probability(self) -> int:
        if self.stage is not None and self.stage.kind != "open":
            return self.stage.probability
        return self.probability if self.probability is not None else (self.stage.probability if self.stage else 0)

    @property
    def weighted_amount(self) -> Decimal:
        return (Decimal(self.amount_tcv or 0) * Decimal(self.effective_probability) / Decimal(100)).quantize(
            Decimal("0.01")
        )


class LineItem(Base):
    __tablename__ = "opportunity_line_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    opportunity_id: Mapped[int] = mapped_column(ForeignKey("opportunities.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"))
    position: Mapped[int] = mapped_column(Integer, default=0)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    unit: Mapped[str | None] = mapped_column(String(32))
    billing_type: Mapped[str] = mapped_column(String(16), default="recurring")
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    unit_price: Mapped[Decimal] = mapped_column(Money)
    discount_pct: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("0"))
    term_months: Mapped[int | None] = mapped_column(Integer)  # null => opportunity term
    fixed_total: Mapped[Decimal | None] = mapped_column(Money)  # set: the line is worth this, whatever its price
    line_total: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))

    opportunity: Mapped[Opportunity] = relationship(back_populates="line_items")
    product: Mapped[Product | None] = relationship()


class StageHistory(Base):
    __tablename__ = "opportunity_stage_history"
    id: Mapped[int] = mapped_column(primary_key=True)
    opportunity_id: Mapped[int] = mapped_column(ForeignKey("opportunities.id", ondelete="CASCADE"), index=True)
    from_stage_id: Mapped[int | None] = mapped_column(ForeignKey("stages.id", ondelete="SET NULL"))
    to_stage_id: Mapped[int] = mapped_column(ForeignKey("stages.id", ondelete="CASCADE"))
    changed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    changed_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Activity(TimestampMixin, Base):
    __tablename__ = "activities"
    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[str] = mapped_column(String(16))
    subject: Mapped[str] = mapped_column(String(255))
    body: Mapped[str | None] = mapped_column(Text)
    due_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    contact_id: Mapped[int | None] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), index=True)
    opportunity_id: Mapped[int | None] = mapped_column(ForeignKey("opportunities.id", ondelete="CASCADE"), index=True)
    inquiry_id: Mapped[int | None] = mapped_column(ForeignKey("inquiries.id", ondelete="CASCADE"), index=True)
    owner: Mapped[User | None] = relationship(foreign_keys=[owner_id])


class Inquiry(TimestampMixin, Base):
    """A "current activity": a query, RFI, RFP or request that is being worked on but is not (yet) a deal.

    It can be converted into an opportunity when it turns into real business (opportunity_id is then set)."""

    __tablename__ = "inquiries"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(20), default="query", index=True)  # enums.InquiryKind
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)  # enums.InquiryStatus
    priority: Mapped[str] = mapped_column(String(10), default="normal")  # low, normal, high
    channel: Mapped[str | None] = mapped_column(String(20))  # enums.InquiryChannel: how it reached us
    brand_id: Mapped[int | None] = mapped_column(ForeignKey("brands.id"))
    account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"), index=True)
    contact_id: Mapped[int | None] = mapped_column(ForeignKey("contacts.id", ondelete="SET NULL"), index=True)
    referring_platform_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"))
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    received_on: Mapped[dt.date] = mapped_column(Date, server_default=func.current_date())
    due_on: Mapped[dt.date | None] = mapped_column(Date)
    description: Mapped[str | None] = mapped_column(Text)
    outcome: Mapped[str | None] = mapped_column(Text)  # the answer given, or why it was closed
    closed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    opportunity_id: Mapped[int | None] = mapped_column(ForeignKey("opportunities.id", ondelete="SET NULL"))

    brand: Mapped[Brand | None] = relationship()
    account: Mapped[Account | None] = relationship(foreign_keys=[account_id])
    contact: Mapped[Contact | None] = relationship()
    referring_platform: Mapped[Account | None] = relationship(foreign_keys=[referring_platform_id])
    owner: Mapped[User | None] = relationship(foreign_keys=[owner_id])
    opportunity: Mapped[Opportunity | None] = relationship()


class ImportJob(Base):
    __tablename__ = "import_jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    entity: Mapped[str] = mapped_column(String(20))
    filename: Mapped[str] = mapped_column(String(255))
    total: Mapped[int] = mapped_column(Integer, default=0)
    created: Mapped[int] = mapped_column(Integer, default=0)
    updated: Mapped[int] = mapped_column(Integer, default=0)
    skipped: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[list] = mapped_column(JSONB, default=list)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    entity: Mapped[str] = mapped_column(String(40), index=True)
    entity_id: Mapped[int] = mapped_column(Integer, index=True)
    action: Mapped[str] = mapped_column(String(20))
    changes: Mapped[dict] = mapped_column(JSONB, default=dict)
    at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class QuoteTemplate(TimestampMixin, Base):
    """Per-brand, admin-editable layout and wording for quotes."""

    __tablename__ = "quote_templates"
    id: Mapped[int] = mapped_column(primary_key=True)
    brand_id: Mapped[int] = mapped_column(ForeignKey("brands.id", ondelete="CASCADE"), unique=True)
    company_name: Mapped[str] = mapped_column(String(200))
    address: Mapped[str | None] = mapped_column(Text)
    vat_number: Mapped[str | None] = mapped_column(String(60))
    registration: Mapped[str | None] = mapped_column(String(200))
    email: Mapped[str | None] = mapped_column(String(200))
    phone: Mapped[str | None] = mapped_column(String(60))
    website: Mapped[str | None] = mapped_column(String(200))
    logo_data_uri: Mapped[str | None] = mapped_column(Text)
    logo_height: Mapped[int] = mapped_column(Integer, default=36)
    header_show_name: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    header_bg: Mapped[str] = mapped_column(String(9), default="#141A22")
    header_text_color: Mapped[str] = mapped_column(String(9), default="#FFFFFF")
    accent_color: Mapped[str] = mapped_column(String(9), default="#7C5CFF")
    title: Mapped[str] = mapped_column(String(80), default="Quotation")
    intro_text: Mapped[str | None] = mapped_column(Text)
    terms_text: Mapped[str | None] = mapped_column(Text)
    payment_terms: Mapped[str | None] = mapped_column(String(255))
    validity_days: Mapped[int] = mapped_column(Integer, default=30)
    footer_text: Mapped[str | None] = mapped_column(Text)
    show_discount: Mapped[bool] = mapped_column(Boolean, default=True)
    show_signature: Mapped[bool] = mapped_column(Boolean, default=True)
    email_subject: Mapped[str | None] = mapped_column(String(255))
    email_body: Mapped[str | None] = mapped_column(Text)
    brand: Mapped[Brand] = relationship()


class Quote(Base):
    """An immutable snapshot of an opportunity's pricing, rendered to PDF."""

    __tablename__ = "quotes"
    __table_args__ = (UniqueConstraint("number", "version"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    opportunity_id: Mapped[int] = mapped_column(ForeignKey("opportunities.id", ondelete="CASCADE"), index=True)
    brand_id: Mapped[int] = mapped_column(ForeignKey("brands.id"))
    number: Mapped[str] = mapped_column(String(40), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(16), default="draft")  # draft, sent, accepted, rejected, expired
    issue_date: Mapped[dt.date] = mapped_column(Date)
    valid_until: Mapped[dt.date] = mapped_column(Date)
    currency: Mapped[str] = mapped_column(String(3))
    term_months: Mapped[int] = mapped_column(Integer)
    contract_start: Mapped[dt.date | None] = mapped_column(Date)
    contract_end: Mapped[dt.date | None] = mapped_column(Date)
    customer: Mapped[dict] = mapped_column(JSONB, default=dict)
    lines: Mapped[list] = mapped_column(JSONB, default=list)
    amount_tcv: Mapped[Decimal] = mapped_column(Money)
    amount_arr: Mapped[Decimal] = mapped_column(Money)
    amount_recurring: Mapped[Decimal] = mapped_column(Money)
    amount_one_time: Mapped[Decimal] = mapped_column(Money)
    template: Mapped[dict] = mapped_column(JSONB, default=dict)  # snapshot so later template edits don't alter it
    notes: Mapped[str | None] = mapped_column(Text)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[User | None] = relationship()


class Entitlement(TimestampMixin, Base):
    """One licence line a customer owns (e.g. one line of a BMC MarketZone fee report).

    A customer's holding of a product is the set of its lines for that product: see entitlements.holdings()."""

    __tablename__ = "entitlements"
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    reseller_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"))
    brand_id: Mapped[int] = mapped_column(ForeignKey("brands.id"))
    product_name: Mapped[str] = mapped_column(String(255))  # as named in the report: the entitled product
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    license_type: Mapped[str] = mapped_column(String(16), default="term")  # term, support, saas, perpetual
    start_date: Mapped[dt.date | None] = mapped_column(Date)
    end_date: Mapped[dt.date | None] = mapped_column(Date, index=True)  # none for a perpetual licence
    net_amount: Mapped[Decimal | None] = mapped_column(Money)  # invoiced to the customer (BMC: USD Total Net)
    fee_amount: Mapped[Decimal | None] = mapped_column(Money)  # due to Sentry (BMC: Fee)
    country: Mapped[str | None] = mapped_column(String(80))  # where it is sold (BMC: Sold To Country)
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    source: Mapped[str] = mapped_column(String(40), default="manual")  # bmc_mzd, manual
    source_ref: Mapped[str | None] = mapped_column(String(80))  # invoice / credit memo number
    document_date: Mapped[dt.date | None] = mapped_column(Date)  # invoice date: tells how far a report reaches
    report_name: Mapped[str | None] = mapped_column(String(255))
    line_key: Mapped[str | None] = mapped_column(String(400), unique=True)  # makes report imports idempotent
    renewal_notified_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    # the renewal opportunity opened for this licence's renewal (set on the holding's latest line)
    renewal_opportunity_id: Mapped[int | None] = mapped_column(ForeignKey("opportunities.id", ondelete="SET NULL"))
    lapse_resolved_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    lapse_resolved_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    lapse_resolution: Mapped[str | None] = mapped_column(Text)

    account: Mapped[Account] = relationship(foreign_keys=[account_id])
    reseller: Mapped[Account | None] = relationship(foreign_keys=[reseller_id])
    lapse_resolved_by: Mapped[User | None] = relationship()


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(40))  # renewal_due, ...
    title: Mapped[str] = mapped_column(String(255))
    body: Mapped[str | None] = mapped_column(Text)
    link: Mapped[str | None] = mapped_column(String(255))  # path in the web app
    read_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MailingList(TimestampMixin, Base):
    """A list of contacts to email: a static list (leads, an event's attendees...) or newsletter subscribers."""

    __tablename__ = "mailing_lists"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160), unique=True)
    kind: Mapped[str] = mapped_column(String(16), default="list")  # list, newsletter
    description: Mapped[str | None] = mapped_column(Text)
    brand_id: Mapped[int | None] = mapped_column(ForeignKey("brands.id", ondelete="SET NULL"))
    brand: Mapped[Brand | None] = relationship()


class ListMember(Base):
    __tablename__ = "mailing_list_members"
    __table_args__ = (UniqueConstraint("list_id", "contact_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    list_id: Mapped[int] = mapped_column(ForeignKey("mailing_lists.id", ondelete="CASCADE"), index=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(16), default="subscribed")  # subscribed, unsubscribed, pending
    # pending = signed up on a web form, waiting for the double opt-in confirmation
    source: Mapped[str | None] = mapped_column(String(40))  # manual, filter, import, web form...
    added_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    unsubscribed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    contact: Mapped[Contact] = relationship()


class Audience(TimestampMixin, Base):
    """A dynamic audience (segment): the contacts matching its rules when it is used. See app.audiences."""

    __tablename__ = "audiences"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160), unique=True)
    description: Mapped[str | None] = mapped_column(Text)
    brand_id: Mapped[int | None] = mapped_column(ForeignKey("brands.id", ondelete="SET NULL"))
    rules: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    brand: Mapped[Brand | None] = relationship()


class EmailTemplate(TimestampMixin, Base):
    """Reusable HTML email with merge fields ({first_name}, {company}...), used by campaigns and newsletters."""

    __tablename__ = "email_templates"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    brand_id: Mapped[int | None] = mapped_column(ForeignKey("brands.id", ondelete="SET NULL"))
    subject: Mapped[str] = mapped_column(String(255))
    preheader: Mapped[str | None] = mapped_column(String(255))  # preview text shown by mail clients
    body_html: Mapped[str] = mapped_column(Text)
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    brand: Mapped[Brand | None] = relationship()


class Campaign(TimestampMixin, Base):
    """A bulk email (campaign or newsletter issue). Its content is copied from a template and frozen once sent."""

    __tablename__ = "campaigns"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(16), default="campaign")  # campaign, newsletter
    brand_id: Mapped[int | None] = mapped_column(ForeignKey("brands.id", ondelete="SET NULL"))
    template_id: Mapped[int | None] = mapped_column(ForeignKey("email_templates.id", ondelete="SET NULL"))
    subject: Mapped[str] = mapped_column(String(255), default="")
    preheader: Mapped[str | None] = mapped_column(String(255))
    body_html: Mapped[str] = mapped_column(Text, default="")
    from_name: Mapped[str | None] = mapped_column(String(120))
    reply_to: Mapped[str | None] = mapped_column(String(255))
    list_ids: Mapped[list] = mapped_column(JSONB, default=list)
    audience_ids: Mapped[list] = mapped_column(JSONB, default=list)  # dynamic audiences, resolved when sending starts
    require_consent: Mapped[bool] = mapped_column(Boolean, default=False)
    track_opens: Mapped[bool] = mapped_column(Boolean, default=True)
    track_clicks: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    # draft, scheduled, sending, paused, sent, cancelled
    scheduled_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(500))  # why sending paused
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_by: Mapped[User | None] = relationship()


class CampaignRecipient(Base):
    __tablename__ = "campaign_recipients"
    __table_args__ = (UniqueConstraint("campaign_id", "contact_id"),
                      Index("ix_campaign_recipients_status", "campaign_id", "status"))
    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"))
    contact_id: Mapped[int | None] = mapped_column(ForeignKey("contacts.id", ondelete="SET NULL"), index=True)
    email: Mapped[str] = mapped_column(String(255))
    token: Mapped[str] = mapped_column(String(64), unique=True)  # identifies the recipient in links and the pixel
    status: Mapped[str] = mapped_column(String(16), default="queued")  # queued, sent, failed, skipped
    reason: Mapped[str | None] = mapped_column(String(255))  # why skipped / failed
    sent_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    opened_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    open_count: Mapped[int] = mapped_column(Integer, default=0)
    clicked_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    click_count: Mapped[int] = mapped_column(Integer, default=0)
    unsubscribed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    contact: Mapped[Contact | None] = relationship()


class WebForm(TimestampMixin, Base):
    """A website form (Contact, Quote request, Trial, Newsletter...) that posts submissions to the CRM."""

    __tablename__ = "web_forms"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True)  # in the URL: /api/public/forms/{key}
    name: Mapped[str] = mapped_column(String(160))
    brand_id: Mapped[int | None] = mapped_column(ForeignKey("brands.id", ondelete="SET NULL"))
    lead_source: Mapped[str] = mapped_column(String(40), default="website_contact")
    field_map: Mapped[dict] = mapped_column(JSONB, default=dict)  # website field -> contact field
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    list_id: Mapped[int | None] = mapped_column(ForeignKey("mailing_lists.id", ondelete="SET NULL"))
    auth_mode: Mapped[str] = mapped_column(String(10), default="hmac")  # hmac (server to server), token (browser)
    secret: Mapped[str] = mapped_column(String(80))
    allowed_origins: Mapped[list] = mapped_column(JSONB, default=list)  # e.g. ["https://www.metricshub.com"]
    honeypot_field: Mapped[str | None] = mapped_column(String(64), default="website")
    redirect_url: Mapped[str | None] = mapped_column(String(500))  # thank-you page after a plain HTML post
    confirm_redirect_url: Mapped[str | None] = mapped_column(String(500))  # after the double opt-in confirmation
    confirm_subject: Mapped[str | None] = mapped_column(String(255))
    confirm_body_html: Mapped[str | None] = mapped_column(Text)
    notify_owner: Mapped[bool] = mapped_column(Boolean, default=True)
    rate_limit_per_hour: Mapped[int] = mapped_column(Integer, default=20)  # accepted submissions per IP address
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    brand: Mapped[Brand | None] = relationship()
    owner: Mapped[User | None] = relationship()
    mailing_list: Mapped[MailingList | None] = relationship()


class FormSubmission(Base):
    __tablename__ = "web_form_submissions"
    __table_args__ = (Index("ix_web_form_submissions_rate", "form_id", "ip", "created_at"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    form_id: Mapped[int] = mapped_column(ForeignKey("web_forms.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    status: Mapped[str] = mapped_column(String(16))  # accepted, pending (opt-in), confirmed, spam, error
    email: Mapped[str | None] = mapped_column(String(255))
    contact_id: Mapped[int | None] = mapped_column(ForeignKey("contacts.id", ondelete="SET NULL"))
    contact_created: Mapped[bool] = mapped_column(Boolean, default=False)
    data: Mapped[dict] = mapped_column(JSONB, default=dict)
    ip: Mapped[str | None] = mapped_column(String(45))
    user_agent: Mapped[str | None] = mapped_column(String(255))
    note: Mapped[str | None] = mapped_column(String(500))  # why spam / error, or that the confirmation was sent


class TrackingSite(TimestampMixin, Base):
    """A website carrying the CRM tracking code: page views, custom events and visitors identified by their email
    (forms they fill in, or the site's own identify call). See app.tracking."""

    __tablename__ = "tracking_sites"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(32), unique=True)  # public: it is in the snippet
    name: Mapped[str] = mapped_column(String(120))
    domains: Mapped[list] = mapped_column(JSONB, default=list)  # hostnames; subdomains included
    brand_id: Mapped[int | None] = mapped_column(ForeignKey("brands.id", ondelete="SET NULL"))
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))  # of new contacts
    lead_source: Mapped[str] = mapped_column(String(40), default="website_contact")
    track_utm: Mapped[bool] = mapped_column(Boolean, default=True)  # source, medium, campaign
    track_params: Mapped[bool] = mapped_column(Boolean, default=False)  # gclid, utm_term... (see tracking.PARAMS)
    capture_forms: Mapped[bool] = mapped_column(Boolean, default=True)  # forms with an email field
    require_consent: Mapped[bool] = mapped_column(Boolean, default=False)  # wait for mhcrm.consent(true)
    respect_dnt: Mapped[bool] = mapped_column(Boolean, default=True)  # Do Not Track / Global Privacy Control
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_hit_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    last_hit_url: Mapped[str | None] = mapped_column(String(1000))
    brand: Mapped[Brand | None] = relationship()


class WebVisitor(Base):
    """One browser on a tracked site (a first-party cookie), linked to a contact once identified."""

    __tablename__ = "web_visitors"
    __table_args__ = (UniqueConstraint("site_id", "vid"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    site_id: Mapped[int] = mapped_column(ForeignKey("tracking_sites.id", ondelete="CASCADE"))
    vid: Mapped[str] = mapped_column(String(40))
    contact_id: Mapped[int | None] = mapped_column(ForeignKey("contacts.id", ondelete="SET NULL"), index=True)
    first_seen: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    sessions: Mapped[int] = mapped_column(Integer, default=0)
    page_views: Mapped[int] = mapped_column(Integer, default=0)
    first_touch: Mapped[dict] = mapped_column(JSONB, default=dict)  # source, medium, campaign, referrer, landing...
    last_touch: Mapped[dict] = mapped_column(JSONB, default=dict)  # the latest session that came from somewhere
    user_agent: Mapped[str | None] = mapped_column(String(255))


class WebEvent(Base):
    """A page view, custom event or identification on a tracked site."""

    __tablename__ = "web_events"
    __table_args__ = (Index("ix_web_events_contact", "contact_id", "created_at"),
                      Index("ix_web_events_site_time", "site_id", "created_at"))
    id: Mapped[int] = mapped_column(primary_key=True)
    site_id: Mapped[int] = mapped_column(ForeignKey("tracking_sites.id", ondelete="CASCADE"))
    visitor_id: Mapped[int] = mapped_column(ForeignKey("web_visitors.id", ondelete="CASCADE"), index=True)
    contact_id: Mapped[int | None] = mapped_column(ForeignKey("contacts.id", ondelete="SET NULL"))
    session: Mapped[str | None] = mapped_column(String(40))
    kind: Mapped[str] = mapped_column(String(16))  # page, event, identify
    name: Mapped[str | None] = mapped_column(String(255))  # event name, or the page title
    url: Mapped[str | None] = mapped_column(String(1000))  # without the query string (it may hold personal data)
    referrer: Mapped[str | None] = mapped_column(String(1000))
    props: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SavedView(TimestampMixin, Base):
    """A named set of filters for a page (the pipeline board), private to its owner or shared with everyone."""

    __tablename__ = "saved_views"
    id: Mapped[int] = mapped_column(primary_key=True)
    entity: Mapped[str] = mapped_column(String(20), index=True)  # pipeline
    name: Mapped[str] = mapped_column(String(120))
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    shared: Mapped[bool] = mapped_column(Boolean, default=False)
    filters: Mapped[dict] = mapped_column(JSONB, default=dict)
    owner: Mapped[User] = relationship()


class AppSetting(Base):
    """A setting administrators change in the app (e.g. the email sender), overriding its CRM_* default."""

    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[dict | list | str | int | None] = mapped_column(JSONB)
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                    onupdate=func.now())


class MailConnection(Base):
    """A user's Microsoft 365 sign-in for sending email (Graph delegated permission Mail.Send.Shared)."""

    __tablename__ = "mail_connections"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    account: Mapped[str] = mapped_column(String(255))  # the Microsoft 365 account that signed in
    refresh_token: Mapped[str] = mapped_column(Text)  # encrypted with a key derived from CRM_SECRET_KEY
    scopes: Mapped[str | None] = mapped_column(String(500))
    connected_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_used_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(1000))
    user: Mapped[User] = relationship()


Index("uq_accounts_external", Account.external_source, Account.external_id, unique=True)
Index("uq_opportunities_external", Opportunity.external_source, Opportunity.external_id, unique=True)


# ---------------------------------------------------------------- BMC install base (see install_base.py)
class BmcCustomer(Base):
    """A BMC customer number (CSN) and the account it belongs to: an account can have several (subsidiaries)."""

    __tablename__ = "bmc_customers"
    csn: Mapped[str] = mapped_column(String(40), primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255))  # as BMC names it
    country: Mapped[str | None] = mapped_column(String(80))
    geo: Mapped[str | None] = mapped_column(String(40))
    industry: Mapped[str | None] = mapped_column(String(120))
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                    onupdate=func.now())
    account: Mapped[Account] = relationship()


class InstallBaseImport(Base):
    __tablename__ = "install_base_imports"
    id: Mapped[int] = mapped_column(primary_key=True)
    filename: Mapped[str] = mapped_column(String(255))
    report_date: Mapped[dt.date] = mapped_column(Date, index=True)
    rows: Mapped[int] = mapped_column(Integer, default=0)
    customers: Mapped[int] = mapped_column(Integer, default=0)
    subscriptions: Mapped[int] = mapped_column(Integer, default=0)
    created: Mapped[int] = mapped_column(Integer, default=0)
    updated: Mapped[int] = mapped_column(Integer, default=0)
    dropped: Mapped[int] = mapped_column(Integer, default=0)
    accounts_created: Mapped[int] = mapped_column(Integer, default=0)
    skus: Mapped[int] = mapped_column(Integer, default=0)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class InstallBaseLine(Base):
    """One product line of a customer's BMC subscription, from BMC's install base report (no prices)."""

    __tablename__ = "install_base_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    csn: Mapped[str] = mapped_column(String(40), index=True)
    line_key: Mapped[str] = mapped_column(String(160), unique=True)  # the rate plan charge number
    subscription_number: Mapped[str | None] = mapped_column(String(40), index=True)
    charge_number: Mapped[str | None] = mapped_column(String(40))
    product_sku: Mapped[str | None] = mapped_column(String(40))
    product_name: Mapped[str] = mapped_column(String(255))
    marketing_name: Mapped[str | None] = mapped_column(String(255))
    rate_plan_name: Mapped[str | None] = mapped_column(String(255))  # "... - MZ : resource unit : OPS"
    product_status: Mapped[str | None] = mapped_column(String(30))  # AVAILABLE, TRANSITION, SUPPORT ONLY
    family_code: Mapped[str | None] = mapped_column(String(40))  # ITOM ON PREM, ITOM SAAS
    revenue_type: Mapped[str | None] = mapped_column(String(20))  # License, Support, SaaS
    service_type: Mapped[str | None] = mapped_column(String(20))  # Perpetual, OPS, SaaS
    license_type: Mapped[str | None] = mapped_column(String(30))
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    subscription_start: Mapped[dt.date | None] = mapped_column(Date)
    subscription_end: Mapped[dt.date | None] = mapped_column(Date, index=True)
    product_end: Mapped[dt.date | None] = mapped_column(Date)
    order_date: Mapped[dt.date | None] = mapped_column(Date)  # none where BMC has a 1900 placeholder
    removed: Mapped[bool] = mapped_column(Boolean, default=False)
    tier: Mapped[str | None] = mapped_column(String(40))
    currency: Mapped[str | None] = mapped_column(String(3))
    agreement_number: Mapped[str | None] = mapped_column(String(40))
    agreement_name: Mapped[str | None] = mapped_column(String(255))
    partner_hint: Mapped[str | None] = mapped_column(String(120))  # from the agreement name, often cut short
    country: Mapped[str | None] = mapped_column(String(80))
    geo: Mapped[str | None] = mapped_column(String(40))
    industry: Mapped[str | None] = mapped_column(String(120))
    first_seen: Mapped[dt.date] = mapped_column(Date)  # report dates
    last_seen: Mapped[dt.date] = mapped_column(Date)
    dropped_at: Mapped[dt.date | None] = mapped_column(Date)  # missing from a later report
    renewal_opportunity_id: Mapped[int | None] = mapped_column(ForeignKey("opportunities.id", ondelete="SET NULL"))
    account: Mapped[Account] = relationship()


class BmcSku(Base):
    """BMC's catalogue of Sentry SKUs (the install base report's SKU list)."""

    __tablename__ = "bmc_skus"
    smart_number: Mapped[str] = mapped_column(String(40), primary_key=True)  # marketing schedule smart number
    product_smart_number: Mapped[str | None] = mapped_column(String(40))
    product_name: Mapped[str] = mapped_column(String(255))
    marketing_name: Mapped[str | None] = mapped_column(String(255))
    product_line: Mapped[str | None] = mapped_column(String(40))
    product_family: Mapped[str | None] = mapped_column(String(60))
    segment: Mapped[str | None] = mapped_column(String(60))
    sub_segment: Mapped[str | None] = mapped_column(String(60))
    status: Mapped[str | None] = mapped_column(String(30))
    schedule_status: Mapped[str | None] = mapped_column(String(30))
    obsolete_on: Mapped[dt.date | None] = mapped_column(Date)  # projected obsolete date (POD)
    code: Mapped[str | None] = mapped_column(String(40))
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                    onupdate=func.now())


# ---------------------------------------------------------------- custom reports (see reports.py)
class Report(TimestampMixin, Base):
    """A saved report: sections, period and filters; optionally emailed to CRM users on a schedule."""

    __tablename__ = "reports"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    shared: Mapped[bool] = mapped_column(Boolean, default=False)  # everyone can see and run it (only owner edits)
    period: Mapped[str] = mapped_column(String(30), default="last_7_days")
    brand_id: Mapped[int | None] = mapped_column(ForeignKey("brands.id", ondelete="SET NULL"))
    owner_ids: Mapped[list] = mapped_column(JSONB, default=list)  # only these people's deals, activities...
    sections: Mapped[list] = mapped_column(JSONB, default=list)  # [{"key": ..., "options": {...}}]
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    frequency: Mapped[str] = mapped_column(String(16), default="none")  # none, daily, weekdays, weekly, monthly
    weekday: Mapped[int | None] = mapped_column(Integer)  # 0 = Monday
    month_day: Mapped[int | None] = mapped_column(Integer)  # 1-31 (the month's last day when shorter)
    hour: Mapped[int] = mapped_column(Integer, default=8)  # local hour in `timezone`
    recipient_ids: Mapped[list] = mapped_column(JSONB, default=list)  # CRM users only
    attach_pdf: Mapped[bool] = mapped_column(Boolean, default=True)
    attach_xlsx: Mapped[bool] = mapped_column(Boolean, default=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    next_run_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    last_sent_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    owner: Mapped[User | None] = relationship()


class ReportRun(Base):
    __tablename__ = "report_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"), index=True)
    trigger: Mapped[str] = mapped_column(String(16))  # schedule, manual, test
    status: Mapped[str] = mapped_column(String(16))  # sent, failed
    recipients: Mapped[list] = mapped_column(JSONB, default=list)
    error: Mapped[str | None] = mapped_column(Text)
    by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
