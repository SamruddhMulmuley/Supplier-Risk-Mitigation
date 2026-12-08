// Friendly names for the API's response shapes. The shapes themselves are generated from the
// backend's OpenAPI schema into api-types.ts (`npm run gen:api`), so a field renamed or removed
// on the server breaks `npm run typecheck` here instead of failing quietly at runtime.
import type { components } from "./api-types";

type S = components["schemas"];

export type Page<T> = { items: T[]; total: number; limit: number; offset: number };

export type UserOut = S["UserOut"];
export type AuditEntry = S["AuditEntry"];
export type AuditPage = S["AuditPage"];
export type ActionOut = S["ActionOut"];
export type ActionPage = S["ActionPage"];
export type ActionIn = S["ActionIn"];
export type DecisionOut = S["DecisionOut"];
export type DecisionPage = S["DecisionPage"];
export type IncidentOut = S["IncidentOut"];
export type IncidentPage = S["IncidentPage"];
export type ImportBatchOut = S["ImportBatchOut"];
export type ImportBatchPage = S["Page_ImportBatchOut_"];
export type ImportsInfo = S["ImportsInfo"];
export type SupplierRow = S["SupplierRow"];
export type PartRow = S["PartRow"];
export type ProductOut = S["ProductOut"];
export type Downstream = S["Downstream"];
export type SinglePoints = S["SinglePoints"];
export type ChainMap = S["ChainMap"];
export type RegionImpact = S["RegionImpact"];
export type ContainmentOut = S["ContainmentOut"];
export type ContainmentPage = S["ContainmentPage"];
export type CarOut = S["CarOut"];
export type CarPage = S["CarPage"];
