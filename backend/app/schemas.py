"""Response shapes of the main list endpoints.

They are the contract with the UI: FastAPI checks every response against them, and
`extra="forbid"` makes a field the model does not declare an error (500) rather than a
silent drop, so the tests catch drift in both directions. The OpenAPI schema built from
them is exported to frontend/openapi.json and turned into TypeScript types
(frontend/src/api-types.ts) with `npm run gen:api`; a test fails if the export is stale.

Dates and timestamps are ISO strings, exactly as the API has always sent them."""
from __future__ import annotations

from typing import Any, Generic, Optional, TypeVar

from pydantic import BaseModel, ConfigDict

T = TypeVar("T")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Page(Strict, Generic[T]):
    items: list[T]
    total: int
    limit: int
    offset: int


# ------------------------------------------------------------------ people

class UserOut(Strict):
    id: int
    username: str
    display_name: str
    role: str
    title: str


# ------------------------------------------------------------------ audit

class AuditEntry(Strict):
    id: int
    at: str
    username: str
    action: str
    entity: str
    entity_id: Optional[str]
    details: dict[str, Any]
    hash: Optional[str]


class AuditPage(Page[AuditEntry]):
    actions: list[str]
    users: list[str]


# ------------------------------------------------------------------ supplier actions

class ActionOut(Strict):
    id: int
    title: str
    owner: str
    status: str
    source: str
    due_date: Optional[str]
    overdue: bool
    days_to_due: Optional[int]
    supplier_id: Optional[int]
    supplier_name: Optional[str]
    site_id: Optional[int]
    site_code: Optional[str]
    created_by: Optional[str]
    created_at: Optional[str]
    closed_by: Optional[str]
    closed_at: Optional[str]
    close_note: str


class ActionCounts(Strict):
    open: int
    overdue: int
    auto: int
    mine: int
    mine_overdue: int


class ActionPage(Page[ActionOut]):
    counts: ActionCounts
    users: list[str]


# ------------------------------------------------------------------ decisions

class DecisionOut(Strict):
    id: int
    incident_id: Optional[int]
    scenario_id: Optional[int]
    part_id: int
    plant_id: int
    option: str
    source_id: Optional[int]
    capacity_pool_id: Optional[int]
    allocated_qty: float
    estimated_cost: float
    rationale: str
    owner: str
    due_date: str
    status: str
    proposed_by: str
    approved_by: Optional[str]
    approved_at: Optional[str]
    completion_note: str
    completed_at: Optional[str]
    verified_by: Optional[str]
    verified_at: Optional[str]
    verification_note: str
    created_at: str
    details: Optional[dict[str, Any]]
    part_number: str
    plant_code: str
    site_code: Optional[str]
    overdue: bool
    comment_count: int = 0


class DecisionPage(Page[DecisionOut]):
    counts: dict[str, int]  # every status, over all decisions (not just this page)


# ------------------------------------------------------------------ incidents

class IncidentSiteOut(Strict):
    site_id: int
    site_code: str
    site_name: str
    supplier: str
    expected_restart_date: Optional[str]
    restart_to_ship_days: int
    capacity_pct: float


class IncidentOut(Strict):
    id: int
    site_id: int
    incident_type: str
    title: str
    start_date: str
    expected_restart_date: Optional[str]
    restart_to_ship_days: int
    capacity_pct: Optional[float]
    notes: str
    status: str
    created_by: str
    created_at: str
    site_code: str
    site_name: str
    supplier: str
    sites: list[IncidentSiteOut]


class IncidentPage(Page[IncidentOut]):
    counts: dict[str, int]


# ------------------------------------------------------------------ imports

class ImportBatchOut(Strict):
    id: int
    entity: str
    filename: str
    status: str
    created_at: str
    committed_at: Optional[str]
    created_by: str
    summary: dict[str, Any]


class ImportLimits(Strict):
    max_bytes: int
    max_rows: int


class ImportsInfo(Strict):
    entities: list[str]
    templates: dict[str, list[str]]
    required: dict[str, list[str]]
    freshness: dict[str, Optional[str]]
    limits: ImportLimits


# ------------------------------------------------------------------ master data

class ComplianceOut(Strict):
    state: str            # clear | review | blocked | not_screened | overdue
    label: str
    status: Optional[str]
    screened_on: Optional[str]
    rescreen_due: Optional[str]
    notes: str
    usable: bool


class SupplierRow(Strict):
    id: int
    code: str
    name: str
    country: str
    status: str
    owner: str
    sites: list[str]
    approved_sources: int
    critical_parts: int
    assessed_risk: Optional[str]
    evidence_confidence: Optional[str]
    suggested_risk: Optional[str]
    overridden: bool
    next_review_due: Optional[str]
    review_status: str
    days_to_review: Optional[int]
    otd_pct: Optional[float]
    otd_request_pct: Optional[float]
    dpm: Optional[float]
    open_actions: int
    compliance: ComplianceOut


class SourceBrief(Strict):
    site_code: str
    role: str
    approval_status: str
    incomplete: list[str]


class PartRow(Strict):
    id: int
    part_number: str
    description: str
    uom: str
    criticality: str
    current_revision: str
    sources_by_plant: dict[str, list[SourceBrief]]


# ------------------------------------------------------------------ the wider chain (Batch 6)

class BomItem(Strict):
    part_id: int
    part_number: str
    description: str
    criticality: str
    qty_per: float


class ProductOut(Strict):
    id: int
    code: str
    name: str
    customer: str
    plant_id: int
    plant_code: str
    build_per_day: Optional[float]
    price_per_unit: Optional[float]
    margin_pct: Optional[float] = None
    revenue_per_day: Optional[float]
    bom: list[BomItem]


class ProductImpact(Strict):
    product_id: int
    code: str
    name: str
    customer: str
    qty_per: Optional[float]
    build_per_day: Optional[float]
    price_per_unit: Optional[float]
    share_pct: Optional[float]
    part_units_short: Optional[float]
    finished_units_short: Optional[float]
    revenue_at_risk: Optional[float]
    margin_pct: Optional[float] = None
    margin_at_risk: Optional[float] = None
    first_affected: Optional[str]
    short_of: list[int]


class CustomerImpact(Strict):
    customer: str
    products: list[str]
    finished_units_short: Optional[float]
    revenue_at_risk: Optional[float]
    revenue_unknown: bool
    margin_at_risk: Optional[float] = None
    first_affected: Optional[str]


class Downstream(Strict):
    products: list[ProductImpact]
    customers: list[CustomerImpact]
    finished_units_short: Optional[float]
    revenue_at_risk: Optional[float]
    margin_at_risk: Optional[float] = None
    margin_unknown: bool = False
    flags: list[str]


class SpofFlag(Strict):
    key: str
    label: str
    detail: str


class SpofSource(Strict):
    site_code: str
    supplier: str
    country: str
    role: str
    approval_status: str
    tier2: list[str]


class SpofRow(Strict):
    part_id: int
    part_number: str
    description: str
    criticality: str
    plant_id: int
    plant_code: str
    sources: list[SpofSource]
    approved_sources: int
    suppliers: int
    countries: list[str]
    shared_tier2: list[str]
    tier2_unknown_sites: list[str]
    flags: list[SpofFlag]
    score: int
    severity: str
    sole_source: bool = False
    mitigation: Optional[str] = None
    products: list[str]
    customers: list[str]
    revenue_per_day: Optional[float]
    days_of_cover: Optional[float]


class SinglePoints(Strict):
    as_of: str
    items: list[SpofRow]
    counts: dict[str, int]
    at_risk: int
    revenue_per_day_exposed: Optional[float]


class MapPlant(Strict):
    id: int
    code: str
    name: str
    city: str
    country: str
    lat: Optional[float]
    lon: Optional[float]


class MapSite(Strict):
    id: int
    code: str
    name: str
    supplier: str
    supplier_id: int
    city: str
    country: str
    lat: Optional[float]
    lon: Optional[float]
    status: str
    parts: list[str]
    incident: bool


class MapTier2(Strict):
    code: str
    name: str
    city: str
    country: str
    lat: Optional[float]
    lon: Optional[float]
    materials: list[str]
    feeds: list[str]


class MapLane(Strict):
    site_id: int
    plant_id: int
    parts: list[str]
    role: str


class MapTier2Link(Strict):
    tier2_code: str
    site_id: int
    material: str
    part_number: Optional[str]


class ChainMap(Strict):
    plants: list[MapPlant]
    sites: list[MapSite]
    tier2: list[MapTier2]
    lanes: list[MapLane]
    tier2_links: list[MapTier2Link]
    missing_location: list[str]


class HitSource(Strict):
    site_code: str
    role: str
    why: str


class RegionAffected(Strict):
    part_id: int
    part_number: str
    description: str
    criticality: str
    plant_id: int
    plant_code: str
    hit_sources: list[HitSource]
    covered_by: list[str]
    covered: bool
    usable_qty: Optional[float]
    demand_per_day: Optional[float]
    days_of_cover: Optional[float]
    inventory_as_of: Optional[str]
    gap_days: Optional[float]
    part_units_short: Optional[float]
    products: list[str]


class LatLon(Strict):
    lat: float
    lon: float


class RegionSite(Strict):
    id: int
    code: str
    supplier: str
    city: str


class RegionPlant(Strict):
    id: int
    code: str
    name: str


class RegionTier2(Strict):
    code: str
    name: str
    city: str


class RegionImpact(Strict):
    center: LatLon
    radius_km: float
    outage_days: int
    sites: list[RegionSite]
    plants: list[RegionPlant]
    tier2: list[RegionTier2]
    indirect_sites: list[str]
    affected: list[RegionAffected]
    impact: Downstream
    basis: str


# ------------------------------------------------------------------ quality (Batch 7)

class ContainmentTotals(Strict):
    lots: int
    received: Optional[float]
    on_hand: Optional[float]
    held: Optional[float]
    consumed: Optional[float]
    good: Optional[float]
    rejected: Optional[float]
    to_hold: int
    to_disposition: int
    estimated: bool


class ContainmentOut(Strict):
    id: int
    number: str
    title: str
    defect: str
    severity: str
    status: str
    part_id: int
    part_number: str
    part_description: str
    criticality: str
    site_id: int
    site_code: str
    supplier_id: int
    supplier: str
    lot_numbers: list[str]
    received_from: Optional[str]
    received_to: Optional[str]
    owner: str
    created_by: str
    created_at: str
    contained_at: Optional[str]
    closed_by: Optional[str]
    closed_at: Optional[str]
    close_note: str
    customer_decision: Optional[str]
    car_id: Optional[int]
    car_number: Optional[str]
    plants: list[str]
    totals: ContainmentTotals


class ContainmentPage(Page[ContainmentOut]):
    counts: dict[str, int]


class CarStep(Strict):
    stage: str
    label: str
    state: str


class CarOut(Strict):
    id: int
    number: str
    title: str
    problem: str
    severity: str
    supplier_id: int
    supplier: str
    site_id: int
    site_code: str
    part_id: Optional[int]
    part_number: Optional[str]
    containment_id: Optional[int]
    containment_number: Optional[str]
    owner: str
    supplier_contact: str
    issued_on: str
    stage: str
    stage_label: str
    stage_due: Optional[str]
    overdue: bool
    days_to_due: Optional[int]
    age_days: int
    rejections: int
    containment_response: str
    root_cause: str
    corrective_action: str
    preventive_action: str
    implemented_on: Optional[str]
    effective: Optional[bool]
    closed_by: Optional[str]
    closed_at: Optional[str]
    close_note: str
    created_by: str
    steps: list[CarStep]


class CarPage(Page[CarOut]):
    counts: dict[str, int]
