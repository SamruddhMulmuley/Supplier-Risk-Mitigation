from __future__ import annotations

from datetime import date, datetime, time, timezone
from typing import Optional

from sqlalchemy import (JSON, Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, String, Text, Time,
                        UniqueConstraint, func, text)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow():
    """Naive UTC timestamp (stored without zone in both SQLite and PostgreSQL)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


now = utcnow


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    display_name: Mapped[str] = mapped_column(String(128))
    role: Mapped[str] = mapped_column(String(16))  # viewer | analyst | approver
    title: Mapped[str] = mapped_column(String(128), default="")
    # SSO: users signing in through OIDC are created on first login (auth_source="oidc")
    # and their role is re-derived from the identity provider's groups on every request.
    auth_source: Mapped[str] = mapped_column(String(16), default="demo")  # demo | oidc
    external_subject: Mapped[Optional[str]] = mapped_column(String(255), unique=True, nullable=True)
    email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    # Batch 13: personal preferences. language None = follow the browser; theme system | light | dark
    language: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)
    theme: Mapped[str] = mapped_column(String(8), default="system", server_default="system")


class Supplier(Base):
    __tablename__ = "suppliers"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    country: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(16), default="approved")  # approved|restricted|hold
    owner: Mapped[str] = mapped_column(String(64), default="")
    # On-time delivery tolerance window, set by the buyer. A receipt is on time if it arrives no more
    # than otd_early_days before and no more than otd_late_days after the date. None early = any early is fine.
    otd_early_days: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    otd_late_days: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Batch 10: who to chase, and whether the app chases them automatically
    contact_name: Mapped[str] = mapped_column(String(120), default="", server_default="")
    contact_email: Mapped[str] = mapped_column(String(200), default="", server_default="")
    auto_chase: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    # Batch 15: trade-compliance screening (denied-party lists, forced-labour laws, conflict minerals).
    # None = never screened. clear | review (a possible match or open question) | blocked (do not buy).
    compliance_status: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    compliance_screened_on: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    compliance_notes: Mapped[str] = mapped_column(String(500), default="", server_default="")
    sites: Mapped[list["SupplierSite"]] = relationship(back_populates="supplier")


class SupplierSite(Base):
    __tablename__ = "supplier_sites"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"))
    name: Mapped[str] = mapped_column(String(200))
    city: Mapped[str] = mapped_column(String(100), default="")
    country: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(16), default="approved")
    # Location for the map and region events (decimal degrees; None = not known).
    lat: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    lon: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    supplier: Mapped[Supplier] = relationship(back_populates="sites")


class Plant(Base):
    __tablename__ = "plants"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    receipt_cutoff: Mapped[time] = mapped_column(Time, default=time(14, 0))
    inspection_days: Mapped[int] = mapped_column(Integer, default=0)
    city: Mapped[str] = mapped_column(String(100), default="", server_default="")
    country: Mapped[str] = mapped_column(String(64), default="", server_default="")
    lat: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    lon: Mapped[Optional[float]] = mapped_column(Float, nullable=True)


class Part(Base):
    __tablename__ = "parts"
    id: Mapped[int] = mapped_column(primary_key=True)
    part_number: Mapped[str] = mapped_column(String(64), unique=True)
    description: Mapped[str] = mapped_column(String(200))
    uom: Mapped[str] = mapped_column(String(16), default="EA")
    uom_conversions: Mapped[dict] = mapped_column(JSON, default=dict)  # {"BOX": 50} -> 1 BOX = 50 EA
    criticality: Mapped[str] = mapped_column(String(1), default="B")  # A | B | C
    current_revision: Mapped[str] = mapped_column(String(16), default="A")
    unit_cost: Mapped[float] = mapped_column(Float, default=0)
    # Cost of being short, per unit of backlog per day (line stoppage, premium freight, penalties).
    # None = unknown: scenario costs then compare by backlog only.
    shortage_cost_per_unit_day: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    # Batch 15: sole source = no other supplier in the market can make it (a design or market limit);
    # single source = only one approved today, by choice. They need different mitigation.
    sole_source: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))


class CapacityPool(Base):
    """Capacity at a supplier site that may be shared across buying plants."""
    __tablename__ = "capacity_pools"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    site_id: Mapped[int] = mapped_column(ForeignKey("supplier_sites.id"))
    part_id: Mapped[int] = mapped_column(ForeignKey("parts.id"))
    capacity_units: Mapped[Optional[float]] = mapped_column(Float, nullable=True)  # per period, None=unknown
    period_days: Mapped[int] = mapped_column(Integer, default=7)
    allocation_known: Mapped[bool] = mapped_column(Boolean, default=True)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)


class ApprovedSource(Base):
    __tablename__ = "approved_sources"
    __table_args__ = (UniqueConstraint("part_id", "plant_id", "site_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    part_id: Mapped[int] = mapped_column(ForeignKey("parts.id"))
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    site_id: Mapped[int] = mapped_column(ForeignKey("supplier_sites.id"))
    role: Mapped[str] = mapped_column(String(16), default="primary")  # primary | alternate
    approval_status: Mapped[str] = mapped_column(String(16), default="approved")  # approved|conditional|pending|disqualified
    approved_revision: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    unit_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    premium_per_unit: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    activation_days: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    production_days: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    transit_days: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    tooling_status: Mapped[str] = mapped_column(String(16), default="unknown")  # ready|not_ready|unknown
    tooling_lead_days: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    requalification_days: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    capacity_pool_id: Mapped[Optional[int]] = mapped_column(ForeignKey("capacity_pools.id"), nullable=True)
    freight_cost: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    min_order_qty: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    order_multiple: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    buyer: Mapped[str] = mapped_column(String(64), default="")
    verified_fields: Mapped[list] = mapped_column(JSON, default=list)
    part: Mapped[Part] = relationship()
    plant: Mapped[Plant] = relationship()
    site: Mapped[SupplierSite] = relationship()
    pool: Mapped[Optional[CapacityPool]] = relationship()


# --------------------------------------------------------------------------- the wider chain (Batch 6)

class Product(Base):
    """A finished product built at a plant and sold to a customer. build_per_day x the BOM
    quantity is how much of each part it uses, which is how a part shortage is shared out
    between the products that use the part."""
    __tablename__ = "products"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    customer: Mapped[str] = mapped_column(String(200), default="")
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    build_per_day: Mapped[Optional[float]] = mapped_column(Float, nullable=True)   # None = unknown
    price_per_unit: Mapped[Optional[float]] = mapped_column(Float, nullable=True)  # None = unknown
    # Batch 15: gross margin as a % of price, for margin at risk. None = unknown.
    margin_pct: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    plant: Mapped[Plant] = relationship()


class BomLine(Base):
    """One level: the parts this app buys that go into a finished product."""
    __tablename__ = "bom_lines"
    __table_args__ = (UniqueConstraint("product_id", "part_id", name="uq_bom_product_part"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    part_id: Mapped[int] = mapped_column(ForeignKey("parts.id"))
    qty_per: Mapped[float] = mapped_column(Float)
    product: Mapped[Product] = relationship()
    part: Mapped[Part] = relationship()


class Tier2Link(Base):
    """A tier-1 site's own supplier (tier 2). The same tier2_code on several links is the same
    company location, which is how a dependency shared by "independent" sources is found."""
    __tablename__ = "tier2_links"
    __table_args__ = (UniqueConstraint("site_id", "tier2_code", "material", name="uq_tier2_site_code_material"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    site_id: Mapped[int] = mapped_column(ForeignKey("supplier_sites.id"))
    tier2_code: Mapped[str] = mapped_column(String(64))
    tier2_name: Mapped[str] = mapped_column(String(200))
    material: Mapped[str] = mapped_column(String(120))
    part_id: Mapped[Optional[int]] = mapped_column(ForeignKey("parts.id"), nullable=True)  # None = all parts from the site
    city: Mapped[str] = mapped_column(String(100), default="")
    country: Mapped[str] = mapped_column(String(64), default="")
    lat: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    lon: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    share_pct: Mapped[Optional[float]] = mapped_column(Float, nullable=True)  # of the site's need for that material
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    site: Mapped[SupplierSite] = relationship()
    part: Mapped[Optional[Part]] = relationship()


class ImportBatch(Base):
    __tablename__ = "import_batches"
    id: Mapped[int] = mapped_column(primary_key=True)
    entity: Mapped[str] = mapped_column(String(32))
    filename: Mapped[str] = mapped_column(String(200), default="")
    content: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="previewed")  # previewed|committed
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    committed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[str] = mapped_column(String(64), default="")
    summary: Mapped[dict] = mapped_column(JSON, default=dict)


class InventorySnapshot(Base):
    __tablename__ = "inventory_snapshots"
    __table_args__ = (UniqueConstraint("part_id", "plant_id", "as_of"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    part_id: Mapped[int] = mapped_column(ForeignKey("parts.id"))
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    as_of: Mapped[date] = mapped_column(Date)
    usable_qty: Mapped[float] = mapped_column(Float)
    quarantined_qty: Mapped[float] = mapped_column(Float, default=0)
    import_batch_id: Mapped[Optional[int]] = mapped_column(ForeignKey("import_batches.id"), nullable=True)
    imported_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class DemandLine(Base):
    __tablename__ = "demand_lines"
    __table_args__ = (UniqueConstraint("part_id", "plant_id", "demand_date"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    part_id: Mapped[int] = mapped_column(ForeignKey("parts.id"))
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    demand_date: Mapped[date] = mapped_column(Date)
    qty: Mapped[float] = mapped_column(Float)
    # Batch 15: the part of qty backed by firm customer orders; the rest is forecast.
    # None = not split, treated as all firm (the cautious reading).
    firm_qty: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    previous_qty: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    changed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    import_batch_id: Mapped[Optional[int]] = mapped_column(ForeignKey("import_batches.id"), nullable=True)
    imported_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class POLine(Base):
    __tablename__ = "po_lines"
    __table_args__ = (UniqueConstraint("po_number", "line_number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    po_number: Mapped[str] = mapped_column(String(32))
    line_number: Mapped[int] = mapped_column(Integer)
    part_id: Mapped[int] = mapped_column(ForeignKey("parts.id"))
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    site_id: Mapped[int] = mapped_column(ForeignKey("supplier_sites.id"))
    qty: Mapped[float] = mapped_column(Float)
    uom: Mapped[str] = mapped_column(String(16), default="EA")
    order_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    original_commit_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    previous_commit_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    commit_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)  # current dock date
    arrival_time: Mapped[Optional[time]] = mapped_column(Time, nullable=True)
    commit_changed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    in_transit: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | received | cancelled
    buyer: Mapped[str] = mapped_column(String(64), default="")
    import_batch_id: Mapped[Optional[int]] = mapped_column(ForeignKey("import_batches.id"), nullable=True)
    imported_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    part: Mapped[Part] = relationship()
    plant: Mapped[Plant] = relationship()
    site: Mapped[SupplierSite] = relationship()


class POCommitHistory(Base):
    __tablename__ = "po_commit_history"
    id: Mapped[int] = mapped_column(primary_key=True)
    po_line_id: Mapped[int] = mapped_column(ForeignKey("po_lines.id"))
    commit_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    import_batch_id: Mapped[Optional[int]] = mapped_column(ForeignKey("import_batches.id"), nullable=True)


class ReceiptRecord(Base):
    """Historical receipts with inspection outcome: basis for OTD, DPM, lead time."""
    __tablename__ = "receipt_records"
    id: Mapped[int] = mapped_column(primary_key=True)
    receipt_number: Mapped[str] = mapped_column(String(32), unique=True)
    po_number: Mapped[str] = mapped_column(String(32), default="")
    part_id: Mapped[int] = mapped_column(ForeignKey("parts.id"))
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    site_id: Mapped[int] = mapped_column(ForeignKey("supplier_sites.id"))
    order_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    commit_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)  # original commitment
    requested_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)  # date the buyer asked for
    received_date: Mapped[date] = mapped_column(Date)
    qty: Mapped[float] = mapped_column(Float)
    inspected_qty: Mapped[float] = mapped_column(Float, default=0)
    defective_qty: Mapped[float] = mapped_column(Float, default=0)
    lot_number: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)  # supplier lot
    import_batch_id: Mapped[Optional[int]] = mapped_column(ForeignKey("import_batches.id"), nullable=True)


class QualificationEvidence(Base):
    __tablename__ = "qualification_evidence"
    __table_args__ = (UniqueConstraint("site_id", "evidence_type", "reference"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    site_id: Mapped[int] = mapped_column(ForeignKey("supplier_sites.id"))
    part_id: Mapped[Optional[int]] = mapped_column(ForeignKey("parts.id"), nullable=True)
    evidence_type: Mapped[str] = mapped_column(String(32))  # PPAP, ISO9001, IATF16949, FAI, audit
    reference: Mapped[str] = mapped_column(String(64))
    revision: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    issued_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    expiry_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="valid")
    import_batch_id: Mapped[Optional[int]] = mapped_column(ForeignKey("import_batches.id"), nullable=True)


class Incident(Base):
    __tablename__ = "incidents"
    id: Mapped[int] = mapped_column(primary_key=True)
    site_id: Mapped[int] = mapped_column(ForeignKey("supplier_sites.id"))
    incident_type: Mapped[str] = mapped_column(String(32), default="site_outage")
    title: Mapped[str] = mapped_column(String(200))
    start_date: Mapped[date] = mapped_column(Date)
    expected_restart_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    restart_to_ship_days: Mapped[int] = mapped_column(Integer, default=2)
    # Partial outage: % of normal output the site still ships until restart (0 = fully down).
    capacity_pct: Mapped[float] = mapped_column(Float, default=0, server_default="0")
    notes: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | monitoring | closed
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    # Batch 9: what really happened, for the after-action replay
    actual_restart_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    site: Mapped[SupplierSite] = relationship()
    extra_sites: Mapped[list["IncidentSite"]] = relationship(order_by="IncidentSite.id", cascade="all, delete-orphan")


class Scenario(Base):
    """A scenario run. Inputs are frozen so the result can be reproduced; it never
    changes operational records."""
    __tablename__ = "scenarios"
    id: Mapped[int] = mapped_column(primary_key=True)
    incident_id: Mapped[Optional[int]] = mapped_column(ForeignKey("incidents.id"), nullable=True)
    kind: Mapped[str] = mapped_column(String(32), default="outage_response")
    part_id: Mapped[int] = mapped_column(ForeignKey("parts.id"))
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    request: Mapped[dict] = mapped_column(JSON)
    frozen_inputs: Mapped[dict] = mapped_column(JSON)
    results: Mapped[dict] = mapped_column(JSON)
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Decision(Base):
    __tablename__ = "decisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    incident_id: Mapped[Optional[int]] = mapped_column(ForeignKey("incidents.id"), nullable=True)
    scenario_id: Mapped[Optional[int]] = mapped_column(ForeignKey("scenarios.id"), nullable=True)
    part_id: Mapped[int] = mapped_column(ForeignKey("parts.id"))
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    option: Mapped[str] = mapped_column(String(32))  # alternate_source | expedite | accept_shortage | ...
    source_id: Mapped[Optional[int]] = mapped_column(ForeignKey("approved_sources.id"), nullable=True)
    capacity_pool_id: Mapped[Optional[int]] = mapped_column(ForeignKey("capacity_pools.id"), nullable=True)
    allocated_qty: Mapped[float] = mapped_column(Float, default=0)
    estimated_cost: Mapped[float] = mapped_column(Float, default=0)
    rationale: Mapped[str] = mapped_column(Text)
    owner: Mapped[str] = mapped_column(String(64))
    due_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), default="proposed")
    # proposed -> approved | rejected ; approved -> completed ; completed -> verified
    proposed_by: Mapped[str] = mapped_column(String(64))
    approved_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    completion_note: Mapped[str] = mapped_column(Text, default="")
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    verified_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    verification_note: Mapped[str] = mapped_column(Text, default="")
    # The scenario response this decision carries out (type, quantities, dates), for combined plans.
    details: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Assessment(Base):
    __tablename__ = "assessments"
    id: Mapped[int] = mapped_column(primary_key=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"))
    site_id: Mapped[Optional[int]] = mapped_column(ForeignKey("supplier_sites.id"), nullable=True)
    assessed_on: Mapped[date] = mapped_column(Date)
    # dimension -> {"score": 1-5 (5 = highest risk), "evidence": str, "confidence": high|medium|low}
    dimensions: Mapped[dict] = mapped_column(JSON)
    assessed_risk: Mapped[str] = mapped_column(String(16))  # low | medium | high | critical (final)
    # Suggested risk from the weighted dimension scores (evaluation.suggest_risk). When the final risk
    # differs, override_reason is required. Null on assessments recorded before scoring existed.
    suggested_risk: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    risk_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    override_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    next_review_due: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    evidence_confidence: Mapped[str] = mapped_column(String(16))  # high | medium | low
    summary: Mapped[str] = mapped_column(Text, default="")
    assessor: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class SupplierStatusDecision(Base):
    __tablename__ = "supplier_status_decisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"))
    site_id: Mapped[Optional[int]] = mapped_column(ForeignKey("supplier_sites.id"), nullable=True)
    part_id: Mapped[Optional[int]] = mapped_column(ForeignKey("parts.id"), nullable=True)
    decision: Mapped[str] = mapped_column(String(16))  # approved | restricted | hold
    scope: Mapped[str] = mapped_column(String(200), default="")
    effective_from: Mapped[date] = mapped_column(Date)
    effective_to: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    rationale: Mapped[str] = mapped_column(Text)
    decided_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Action(Base):
    """Open actions attached to suppliers (from assessments, audits, incidents)."""
    __tablename__ = "actions"
    __table_args__ = (UniqueConstraint("source_key", name="uq_actions_source_key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    supplier_id: Mapped[Optional[int]] = mapped_column(ForeignKey("suppliers.id"), nullable=True)
    site_id: Mapped[Optional[int]] = mapped_column(ForeignKey("supplier_sites.id"), nullable=True)
    title: Mapped[str] = mapped_column(String(200))
    owner: Mapped[str] = mapped_column(String(64))
    due_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | done
    # manual | certificate | reassessment | first_assessment. System actions carry a source_key so
    # each condition creates one action, and the system closes it when the condition is gone.
    source: Mapped[str] = mapped_column(String(32), default="manual", server_default="manual")
    source_key: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_by: Mapped[str] = mapped_column(String(64), default="system", server_default="system")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=now)
    closed_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    close_note: Mapped[str] = mapped_column(Text, default="", server_default="")


class AuditLog(Base):
    """Append-only. Never update or delete rows; the database refuses it."""
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=now)
    username: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(64))
    entity: Mapped[str] = mapped_column(String(64))
    entity_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    # Tamper evidence: hash = sha256(prev_hash + canonical row). The table is
    # append-only: database triggers reject UPDATE and DELETE (migration 0002).
    prev_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)


# --------------------------------------------------------------------------- exception queue (Batch 2)

class ExceptionItem(Base):
    """One row per exception condition, keyed by a stable `key` (type + record + part + plant).
    Rows are written by services.refresh_exceptions; people change only the workflow fields.

    status: open -> acknowledged -> resolved, or snoozed until a date. `cleared` means the
    condition is no longer present (set by the refresh, never by a person). A snoozed,
    acknowledged or resolved item is reopened automatically if it gets worse."""
    __tablename__ = "exception_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(200), unique=True)
    type: Mapped[str] = mapped_column(String(40))
    part_id: Mapped[int] = mapped_column(ForeignKey("parts.id"))
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    severity: Mapped[str] = mapped_column(String(8))
    key_date: Mapped[date] = mapped_column(Date)
    shortage_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="open")
    owner: Mapped[str] = mapped_column(String(64), default="unassigned")
    owner_set_by_user: Mapped[bool] = mapped_column(Boolean, default=False)
    snoozed_until: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    acknowledged_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    acknowledged_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    status_changed_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    cleared_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    occurrences: Mapped[int] = mapped_column(Integer, default=1)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)


class ExceptionEvent(Base):
    """Everything that happened to an exception: system changes and people's actions/comments."""
    __tablename__ = "exception_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("exception_items.id"), index=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=now)
    username: Mapped[str] = mapped_column(String(64))  # "system" for refresh-driven changes
    kind: Mapped[str] = mapped_column(String(24))
    note: Mapped[str] = mapped_column(Text, default="")
    details: Mapped[dict] = mapped_column(JSON, default=dict)


class ExceptionRun(Base):
    """One queue refresh: when, why, and what changed. The last run of each day is that day's snapshot."""
    __tablename__ = "exception_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    ran_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    as_of: Mapped[date] = mapped_column(Date)
    trigger: Mapped[str] = mapped_column(String(32))
    triggered_by: Mapped[str] = mapped_column(String(64), default="system")
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    counts: Mapped[dict] = mapped_column(JSON, default=dict)


class DemandHistory(Base):
    """Every change to a dated demand quantity, per import batch (full version history)."""
    __tablename__ = "demand_history"
    id: Mapped[int] = mapped_column(primary_key=True)
    part_id: Mapped[int] = mapped_column(ForeignKey("parts.id"))
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    demand_date: Mapped[date] = mapped_column(Date)
    old_qty: Mapped[Optional[float]] = mapped_column(Float, nullable=True)  # None = line did not exist
    new_qty: Mapped[float] = mapped_column(Float)
    recorded_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    import_batch_id: Mapped[Optional[int]] = mapped_column(ForeignKey("import_batches.id"), nullable=True)



# --------------------------------------------------------------------------- Batch 3: planning depth

class IncidentSite(Base):
    """Further supplier sites hit by the same incident (one storm, several sites).
    The incident's own site/restart/capacity fields describe its first site."""
    __tablename__ = "incident_sites"
    __table_args__ = (UniqueConstraint("incident_id", "site_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    incident_id: Mapped[int] = mapped_column(ForeignKey("incidents.id"), index=True)
    site_id: Mapped[int] = mapped_column(ForeignKey("supplier_sites.id"))
    expected_restart_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    restart_to_ship_days: Mapped[int] = mapped_column(Integer, default=2)
    capacity_pct: Mapped[float] = mapped_column(Float, default=0)
    actual_restart_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    site: Mapped[SupplierSite] = relationship()


class SiteClosure(Base):
    """Supplier calendar: days a site does not produce or ship (shutdowns, holidays)."""
    __tablename__ = "site_closures"
    __table_args__ = (UniqueConstraint("site_id", "start_date"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    site_id: Mapped[int] = mapped_column(ForeignKey("supplier_sites.id"), index=True)
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    reason: Mapped[str] = mapped_column(String(200), default="")
    import_batch_id: Mapped[Optional[int]] = mapped_column(ForeignKey("import_batches.id"), nullable=True)


class InventoryLot(Base):
    """Stock at a plant held by lot (quality hold, quarantine). Held lots are never
    counted as usable; a planner can count an expected release in a scenario."""
    __tablename__ = "inventory_lots"
    __table_args__ = (UniqueConstraint("part_id", "plant_id", "lot_number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    part_id: Mapped[int] = mapped_column(ForeignKey("parts.id"))
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    lot_number: Mapped[str] = mapped_column(String(64))
    qty: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(16), default="hold")  # hold | quarantine | released | scrapped
    hold_reason: Mapped[str] = mapped_column(String(200), default="")
    expected_release_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)  # None = unknown
    as_of: Mapped[date] = mapped_column(Date)
    import_batch_id: Mapped[Optional[int]] = mapped_column(ForeignKey("import_batches.id"), nullable=True)
    imported_at: Mapped[datetime] = mapped_column(DateTime, default=now)


# --------------------------------------------------------------------------- quality (Batch 7)

class Containment(Base):
    """A suspect-material containment: which received lots of a part from one supplier site are
    suspect, where that material is now (on hand or already built into products), and what was
    done with each lot. Holding a lot takes it out of usable stock in every projection."""
    __tablename__ = "containments"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(16), unique=True)
    title: Mapped[str] = mapped_column(String(200))
    defect: Mapped[str] = mapped_column(Text, default="")
    severity: Mapped[str] = mapped_column(String(16), default="major")  # minor | major | critical
    part_id: Mapped[int] = mapped_column(ForeignKey("parts.id"))
    site_id: Mapped[int] = mapped_column(ForeignKey("supplier_sites.id"))
    lot_numbers: Mapped[list] = mapped_column(JSON, default=list)  # explicit suspect lots
    received_from: Mapped[Optional[date]] = mapped_column(Date, nullable=True)  # or a received-date range
    received_to: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | contained | closed
    owner: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    contained_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    closed_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    close_note: Mapped[str] = mapped_column(Text, default="")
    customer_decision: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)  # notified | not_required
    part: Mapped[Part] = relationship()
    site: Mapped[SupplierSite] = relationship()
    lots: Mapped[list["ContainmentLot"]] = relationship(back_populates="containment", order_by="ContainmentLot.id")


class ContainmentLot(Base):
    """One suspect receipt (lot) at one plant, frozen when the containment opened."""
    __tablename__ = "containment_lots"
    __table_args__ = (UniqueConstraint("containment_id", "receipt_id", name="uq_containment_receipt"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    containment_id: Mapped[int] = mapped_column(ForeignKey("containments.id"), index=True)
    receipt_id: Mapped[int] = mapped_column(ForeignKey("receipt_records.id"))
    plant_id: Mapped[int] = mapped_column(ForeignKey("plants.id"))
    lot_number: Mapped[str] = mapped_column(String(64))
    received_date: Mapped[date] = mapped_column(Date)
    received_qty: Mapped[float] = mapped_column(Float)
    on_hand_qty: Mapped[float] = mapped_column(Float, default=0)
    on_hand_basis: Mapped[str] = mapped_column(String(16), default="estimate")  # lot_record | estimate
    already_held: Mapped[bool] = mapped_column(Boolean, default=False)  # on an existing quality hold
    held_qty: Mapped[float] = mapped_column(Float, default=0)  # out of usable stock until dispositioned
    held_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    disposition: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)  # use_as_is | sort | scrap | return
    good_qty: Mapped[float] = mapped_column(Float, default=0)
    rejected_qty: Mapped[float] = mapped_column(Float, default=0)
    dispositioned_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    dispositioned_on: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")
    containment: Mapped[Containment] = relationship(back_populates="lots")
    plant: Mapped[Plant] = relationship()


class CorrectiveAction(Base):
    """Supplier corrective action request (8D). Moves through stages, each with a due date:
    containment -> root_cause -> implementation -> verification -> closed (or cancelled)."""
    __tablename__ = "corrective_actions"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(16), unique=True)
    title: Mapped[str] = mapped_column(String(200))
    problem: Mapped[str] = mapped_column(Text, default="")
    severity: Mapped[str] = mapped_column(String(16), default="major")
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"))
    site_id: Mapped[int] = mapped_column(ForeignKey("supplier_sites.id"))
    part_id: Mapped[Optional[int]] = mapped_column(ForeignKey("parts.id"), nullable=True)
    containment_id: Mapped[Optional[int]] = mapped_column(ForeignKey("containments.id"), nullable=True)
    owner: Mapped[str] = mapped_column(String(64))
    supplier_contact: Mapped[str] = mapped_column(String(200), default="")
    issued_on: Mapped[date] = mapped_column(Date)
    stage: Mapped[str] = mapped_column(String(16), default="containment")
    stage_due: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    rejections: Mapped[int] = mapped_column(Integer, default=0)
    containment_response: Mapped[str] = mapped_column(Text, default="")
    root_cause: Mapped[str] = mapped_column(Text, default="")
    corrective_action: Mapped[str] = mapped_column(Text, default="")
    preventive_action: Mapped[str] = mapped_column(Text, default="")
    implemented_on: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    effective: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    closed_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    close_note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    supplier: Mapped[Supplier] = relationship()
    site: Mapped[SupplierSite] = relationship()
    part: Mapped[Optional[Part]] = relationship()
    events: Mapped[list["CorrectiveActionEvent"]] = relationship(order_by="CorrectiveActionEvent.id")


class CorrectiveActionEvent(Base):
    __tablename__ = "corrective_action_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    car_id: Mapped[int] = mapped_column(ForeignKey("corrective_actions.id"), index=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=now)
    username: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16))  # issued | accepted | rejected | verified | reopened | cancelled
    stage: Mapped[str] = mapped_column(String(16))
    note: Mapped[str] = mapped_column(Text, default="")


# --------------------------------------------------------------------------- outside risk signals (Batch 8)

class RiskAlert(Base):
    """An outside event (weather, flood, fire, strike, port closure, unrest...) from a news or
    weather feed, imported as a file. Located by a circle (lat/lon + radius) or, without
    coordinates, by country. Triage: new -> reviewed | dismissed | incident."""
    __tablename__ = "risk_alerts"
    id: Mapped[int] = mapped_column(primary_key=True)
    ref: Mapped[str] = mapped_column(String(64), unique=True)  # the feed's id
    kind: Mapped[str] = mapped_column(String(16), default="other")
    title: Mapped[str] = mapped_column(String(300))
    source: Mapped[str] = mapped_column(String(100), default="")
    url: Mapped[str] = mapped_column(String(500), default="")
    lat: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    lon: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    radius_km: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    country: Mapped[str] = mapped_column(String(64), default="")
    severity: Mapped[str] = mapped_column(String(16), default="medium")  # low | medium | high
    starts_on: Mapped[date] = mapped_column(Date)
    expected_days: Mapped[int] = mapped_column(Integer, default=7)
    received_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    status: Mapped[str] = mapped_column(String(16), default="new")
    reviewed_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")
    incident_id: Mapped[Optional[int]] = mapped_column(ForeignKey("incidents.id"), nullable=True)
    import_batch_id: Mapped[Optional[int]] = mapped_column(ForeignKey("import_batches.id"), nullable=True)


class SupplierFinancial(Base):
    """A credit / financial-health reading for a supplier from a rating agency or credit service."""
    __tablename__ = "supplier_financials"
    __table_args__ = (UniqueConstraint("supplier_id", "as_of", "source", name="uq_financial_supplier_date_source"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    as_of: Mapped[date] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(64), default="")
    rating: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)  # AAA ... D
    default_prob_pct: Mapped[Optional[float]] = mapped_column(Float, nullable=True)  # 12-month PD
    bankruptcy_filing: Mapped[bool] = mapped_column(Boolean, default=False)
    going_concern: Mapped[bool] = mapped_column(Boolean, default=False)  # auditor's going-concern warning
    notes: Mapped[str] = mapped_column(Text, default="")
    import_batch_id: Mapped[Optional[int]] = mapped_column(ForeignKey("import_batches.id"), nullable=True)


class CountryRisk(Base):
    """Country risk reading: overall 1 (low) - 5 (severe), tariff on goods from it, sanctions."""
    __tablename__ = "country_risks"
    __table_args__ = (UniqueConstraint("country", "as_of", name="uq_country_risk_date"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    country: Mapped[str] = mapped_column(String(64))
    as_of: Mapped[date] = mapped_column(Date)
    overall: Mapped[int] = mapped_column(Integer)
    political: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    tariff_pct: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    sanctions: Mapped[bool] = mapped_column(Boolean, default=False)
    notes: Mapped[str] = mapped_column(Text, default="")
    import_batch_id: Mapped[Optional[int]] = mapped_column(ForeignKey("import_batches.id"), nullable=True)


class CommodityPrice(Base):
    __tablename__ = "commodity_prices"
    __table_args__ = (UniqueConstraint("commodity", "as_of", name="uq_commodity_date"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    commodity: Mapped[str] = mapped_column(String(64), index=True)
    as_of: Mapped[date] = mapped_column(Date)
    price: Mapped[float] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(16), default="")  # e.g. USD/t, USD/kg
    import_batch_id: Mapped[Optional[int]] = mapped_column(ForeignKey("import_batches.id"), nullable=True)


class PartCommodity(Base):
    """How much of a commodity one unit of a part contains, in the commodity's price unit."""
    __tablename__ = "part_commodities"
    __table_args__ = (UniqueConstraint("part_id", "commodity", name="uq_part_commodity"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    part_id: Mapped[int] = mapped_column(ForeignKey("parts.id"), index=True)
    commodity: Mapped[str] = mapped_column(String(64))
    qty_per_unit: Mapped[float] = mapped_column(Float)
    passthrough_pct: Mapped[float] = mapped_column(Float, default=100)  # share of a price move the supplier passes on
    import_batch_id: Mapped[Optional[int]] = mapped_column(ForeignKey("import_batches.id"), nullable=True)


# --------------------------------------------------------------------------- Batch 9: planning ahead

class StressTest(Base):
    """A saved stress-test run: every target taken down on its own, then all together.
    Results are stored as computed so later runs can be compared with it."""
    __tablename__ = "stress_tests"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(16))  # suppliers | tier2 | countries
    outage_days: Mapped[int] = mapped_column(Integer)
    targets: Mapped[list] = mapped_column(JSON)
    as_of: Mapped[date] = mapped_column(Date)
    results: Mapped[dict] = mapped_column(JSON)
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


# --------------------------------------------------------------------------- Batch 10: working with suppliers

class PortalAccess(Base):
    """A supplier portal link. Only a SHA-256 hash of the token is stored; the token itself is shown
    once, when the link is created. Scoped to one supplier; it expires and can be revoked."""
    __tablename__ = "portal_access"
    id: Mapped[int] = mapped_column(primary_key=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    label: Mapped[str] = mapped_column(String(120))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    expires_on: Mapped[date] = mapped_column(Date)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    revoked_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    supplier: Mapped[Supplier] = relationship()


class PortalResponse(Base):
    """What a supplier said about a PO line through the portal: confirmed it, or gave a new date."""
    __tablename__ = "portal_responses"
    id: Mapped[int] = mapped_column(primary_key=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    po_line_id: Mapped[int] = mapped_column(ForeignKey("po_lines.id"), index=True)
    access_id: Mapped[int] = mapped_column(ForeignKey("portal_access.id"))
    kind: Mapped[str] = mapped_column(String(16))  # confirm | new_date
    old_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    new_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    reason: Mapped[str] = mapped_column(Text, default="")
    at: Mapped[datetime] = mapped_column(DateTime, default=now)
    acknowledged_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    acknowledged_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    po_line: Mapped[POLine] = relationship()
    supplier: Mapped[Supplier] = relationship()


class Survey(Base):
    """A capacity and continuity survey sent to a supplier and answered in the portal."""
    __tablename__ = "surveys"
    id: Mapped[int] = mapped_column(primary_key=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    title: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(16), default="sent")  # sent | answered | reviewed | cancelled
    sent_by: Mapped[str] = mapped_column(String(64))
    sent_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    due_date: Mapped[date] = mapped_column(Date)
    answers: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    answered_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    reviewed_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    review_note: Mapped[str] = mapped_column(Text, default="")
    supplier: Mapped[Supplier] = relationship()


class ChaseMessage(Base):
    """One reminder to a supplier for one day, listing every PO line or survey it should answer.
    The app writes it to the outbox folder; sending is left to the mail relay."""
    __tablename__ = "chase_messages"
    __table_args__ = (UniqueConstraint("supplier_id", "chase_date", name="uq_chase_supplier_day"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    chase_date: Mapped[date] = mapped_column(Date)
    to_email: Mapped[str] = mapped_column(String(200), default="")
    subject: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    items: Mapped[list] = mapped_column(JSON)  # [{key, kind, po_line_id?, survey_id?, ref, detail, count}]
    status: Mapped[str] = mapped_column(String(16), default="queued")  # queued | written | no_contact
    written_path: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    written_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[str] = mapped_column(String(64), default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    supplier: Mapped[Supplier] = relationship()


# --------------------------------------------------------------------------- leadership reporting (Batch 11)

class ExecSnapshot(Base):
    """The leadership figures for one day, written by each queue refresh (the last one of the day
    wins), so the dashboard can show trends and a past month's report can be rebuilt as it was."""
    __tablename__ = "exec_snapshots"
    id: Mapped[int] = mapped_column(primary_key=True)
    as_of: Mapped[date] = mapped_column(Date, unique=True)
    figures: Mapped[dict] = mapped_column(JSON, default=dict)
    top_risks: Mapped[list] = mapped_column(JSON, default=list)
    source: Mapped[str] = mapped_column(String(16), default="refresh")  # refresh | seed
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


# --------------------------------------------------------------------------- data and integration (Batch 12)

class DataConnection(Base):
    """Where an import comes from without anyone uploading it: a folder the ERP drops files into,
    or a read-only query against the ERP's database. Each run goes through the normal importer."""
    __tablename__ = "data_connections"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    entity: Mapped[str] = mapped_column(String(32))  # an importer template
    kind: Mapped[str] = mapped_column(String(16))  # folder | database
    # folder: {"folder": "erp/po", "pattern": "po_*.csv"}; database: {"url_env": "ERP_SAP_URL", "query": "select ..."}
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    schedule_time: Mapped[Optional[str]] = mapped_column(String(5), nullable=True)  # "02:00" daily; None = by hand
    on_errors: Mapped[str] = mapped_column(String(16), default="skip_rows")  # skip_rows | stop
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class ConnectionRun(Base):
    __tablename__ = "connection_runs"
    __table_args__ = (UniqueConstraint("connection_id", "scheduled_for", name="uq_connection_run_slot"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    connection_id: Mapped[int] = mapped_column(ForeignKey("data_connections.id"), index=True)
    # the day a scheduled run is for (one per connection per day, even with two schedulers); None for runs by hand
    scheduled_for: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    trigger: Mapped[str] = mapped_column(String(16))  # schedule | manual
    started_by: Mapped[str] = mapped_column(String(64), default="system")
    started_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="running")  # running|ok|partial|stopped|failed|no_change
    source: Mapped[str] = mapped_column(String(300), default="")  # the file read, or "query"
    content_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    rows: Mapped[int] = mapped_column(Integer, default=0)
    batch_id: Mapped[Optional[int]] = mapped_column(ForeignKey("import_batches.id"), nullable=True)
    counts: Mapped[dict] = mapped_column(JSON, default=dict)
    message: Mapped[str] = mapped_column(Text, default="")


class ApiKey(Base):
    """A read-only key for another system to pull risk data from /api/v1. Only a hash is kept;
    the key is shown once."""
    __tablename__ = "api_keys"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    prefix: Mapped[str] = mapped_column(String(16))  # first characters, to recognise a key in logs
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    expires_on: Mapped[date] = mapped_column(Date)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    revoked_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    use_count: Mapped[int] = mapped_column(Integer, default=0)


# =========================================================================== Batch 13: team and usability

class Comment(Base):
    """A comment on an incident or a decision. Deleting keeps the row (the thread stays readable)
    and blanks the text; edits keep the time of the last edit. Mentions are the usernames named."""
    __tablename__ = "comments"
    __table_args__ = (Index("ix_comments_entity", "entity_type", "entity_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    entity_type: Mapped[str] = mapped_column(String(16))  # incident | decision
    entity_id: Mapped[int] = mapped_column(Integer)
    author: Mapped[str] = mapped_column(String(64))
    body: Mapped[str] = mapped_column(Text)
    mentions: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    edited_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    deleted_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)


class Notification(Base):
    """Something for one person to see: a mention, or a reply in a thread they took part in."""
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # mention | reply
    actor: Mapped[str] = mapped_column(String(64))
    comment_id: Mapped[int] = mapped_column(ForeignKey("comments.id"))
    entity_type: Mapped[str] = mapped_column(String(16))
    entity_id: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    read_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class SavedView(Base):
    """A person's saved filters for one list page (the page's URL query string)."""
    __tablename__ = "saved_views"
    __table_args__ = (UniqueConstraint("username", "page", "name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), index=True)
    page: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(60))
    params: Mapped[str] = mapped_column(String(1000), default="")
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
