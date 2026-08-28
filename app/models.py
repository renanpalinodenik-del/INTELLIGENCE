from __future__ import annotations

from datetime import date, datetime
from sqlalchemy import (
    Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text,
    UniqueConstraint, Index
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Staff(Base):
    __tablename__ = "staff"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    staff_id: Mapped[int | None] = mapped_column(ForeignKey("staff.id"), nullable=True)
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(180), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(300))
    role: Mapped[str] = mapped_column(String(30), default="seller")  # admin, manager, seller, viewer
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    staff: Mapped[Staff | None] = relationship()


class Partner(Base):
    __tablename__ = "partners"
    id: Mapped[int] = mapped_column(primary_key=True)
    canonical_name: Mapped[str] = mapped_column(String(220), unique=True, index=True)
    segment: Mapped[str | None] = mapped_column(String(80), nullable=True)
    city: Mapped[str | None] = mapped_column(String(120), nullable=True)
    classification: Mapped[int | None] = mapped_column(Integer, nullable=True)
    color: Mapped[str | None] = mapped_column(String(30), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="active")
    visit_cadence_days: Mapped[int] = mapped_column(Integer, default=30)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class PartnerAlias(Base):
    __tablename__ = "partner_aliases"
    id: Mapped[int] = mapped_column(primary_key=True)
    partner_id: Mapped[int] = mapped_column(ForeignKey("partners.id"), index=True)
    alias: Mapped[str] = mapped_column(String(220), index=True)
    source: Mapped[str] = mapped_column(String(40), default="manual")
    source_external_id: Mapped[str | None] = mapped_column(String(180), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    partner: Mapped[Partner] = relationship()
    __table_args__ = (UniqueConstraint("source", "alias", name="uq_alias_source_name"),)


class PortfolioAssignment(Base):
    __tablename__ = "portfolio_assignments"
    id: Mapped[int] = mapped_column(primary_key=True)
    partner_id: Mapped[int] = mapped_column(ForeignKey("partners.id"), index=True)
    staff_id: Mapped[int] = mapped_column(ForeignKey("staff.id"), index=True)
    effective_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    source: Mapped[str] = mapped_column(String(60), default="manual")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    partner: Mapped[Partner] = relationship()
    staff: Mapped[Staff] = relationship()
    __table_args__ = (Index("ix_assignment_current", "staff_id", "effective_to"),)


class Visit(Base):
    __tablename__ = "visits"
    id: Mapped[int] = mapped_column(primary_key=True)
    partner_id: Mapped[int] = mapped_column(ForeignKey("partners.id"), index=True)
    staff_id: Mapped[int] = mapped_column(ForeignKey("staff.id"), index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    status: Mapped[str] = mapped_column(String(30), default="completed")
    visit_type: Mapped[str] = mapped_column(String(30), default="in_person")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    partner: Mapped[Partner] = relationship()
    staff: Mapped[Staff] = relationship()


class Sale(Base):
    __tablename__ = "sales"
    id: Mapped[int] = mapped_column(primary_key=True)
    client_name: Mapped[str | None] = mapped_column(String(220), nullable=True)
    city: Mapped[str | None] = mapped_column(String(120), nullable=True)
    contract_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    value: Mapped[float] = mapped_column(Float, default=0)
    partner_id: Mapped[int | None] = mapped_column(ForeignKey("partners.id"), nullable=True, index=True)
    source: Mapped[str] = mapped_column(String(50), default="excel")
    source_external_id: Mapped[str | None] = mapped_column(String(180), nullable=True, unique=True)
    classification_snapshot: Mapped[int | None] = mapped_column(Integer, nullable=True)
    color_snapshot: Mapped[str | None] = mapped_column(String(30), nullable=True)
    segment_snapshot: Mapped[str | None] = mapped_column(String(80), nullable=True)
    imported_excel_row: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    partner: Mapped[Partner | None] = relationship()


class RdDeal(Base):
    __tablename__ = "rd_deals"
    id: Mapped[int] = mapped_column(primary_key=True)
    external_id: Mapped[str] = mapped_column(String(180), unique=True, index=True)
    title: Mapped[str | None] = mapped_column(String(260), nullable=True)
    external_partner_name: Mapped[str | None] = mapped_column(String(220), nullable=True, index=True)
    partner_id: Mapped[int | None] = mapped_column(ForeignKey("partners.id"), nullable=True, index=True)
    status: Mapped[str | None] = mapped_column(String(40), nullable=True)
    amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at_rd: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    updated_at_rd: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    organization_id: Mapped[str | None] = mapped_column(String(180), nullable=True)
    contact_id: Mapped[str | None] = mapped_column(String(180), nullable=True)
    payload_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    synced_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    partner: Mapped[Partner | None] = relationship()


class Attribution(Base):
    __tablename__ = "attributions"
    id: Mapped[int] = mapped_column(primary_key=True)
    rd_deal_id: Mapped[int] = mapped_column(ForeignKey("rd_deals.id"), unique=True, index=True)
    visit_id: Mapped[int] = mapped_column(ForeignKey("visits.id"), index=True)
    attribution_type: Mapped[str] = mapped_column(String(30))  # same_month / next_month
    days_after_visit: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    deal: Mapped[RdDeal] = relationship()
    visit: Mapped[Visit] = relationship()


class RdWebhookEvent(Base):
    __tablename__ = "rd_webhook_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    transaction_uuid: Mapped[str] = mapped_column(String(180), unique=True, index=True)
    event_name: Mapped[str] = mapped_column(String(80), index=True)
    event_timestamp: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    payload_json: Mapped[str] = mapped_column(Text)
    processed: Mapped[bool] = mapped_column(Boolean, default=False)
    received_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class SellerTarget(Base):
    __tablename__ = "seller_targets"
    id: Mapped[int] = mapped_column(primary_key=True)
    staff_id: Mapped[int] = mapped_column(ForeignKey("staff.id"), index=True)
    month: Mapped[date] = mapped_column(Date, index=True)
    visit_target: Mapped[int] = mapped_column(Integer, default=0)
    coverage_target_pct: Mapped[float] = mapped_column(Float, default=0.0)
    project_target: Mapped[int] = mapped_column(Integer, default=0)
    sales_target: Mapped[float] = mapped_column(Float, default=0.0)
    staff: Mapped[Staff] = relationship()
    __table_args__ = (UniqueConstraint("staff_id", "month", name="uq_staff_month_target"),)


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(120), primary_key=True)
    value: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(80), index=True)
    entity_type: Mapped[str] = mapped_column(String(80), index=True)
    entity_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    before_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    after_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
