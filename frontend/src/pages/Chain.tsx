// Seeing the whole chain: supply map with region events, single points of failure, and the
// product / customer / tier-2 cards used on part, incident and supplier pages.
import { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { geoCircle, geoGraticule10, geoNaturalEarth1, geoPath } from "d3-geo";
import type { GeoPermissibleObjects } from "d3-geo";
import { feature } from "topojson-client";
import world from "world-atlas/countries-110m.json";
import { api, fmt } from "../api";
import { Badge, Card, ErrorBox, Stat, useLoad } from "../components";
import type { ChainMap, Downstream, RegionImpact, SinglePoints } from "../types";
import { Chips, Empty, Help, Skeleton, useDebounced, useSort } from "../ui";

const W = 960;
const H = 470;
// eslint-disable-next-line @typescript-eslint/no-explicit-any
const COUNTRIES = feature(world as any, (world as any).objects.countries) as unknown as GeoPermissibleObjects;

type Region = { lat: number; lon: number; radius_km: number; outage_days: number };

const PRESETS: { label: string; r: Omit<Region, "outage_days"> }[] = [
  { label: "Hurricane over Houston", r: { lat: 29.76, lon: -95.37, radius_km: 150 } },
  { label: "Typhoon over southern Taiwan", r: { lat: 22.63, lon: 120.3, radius_km: 200 } },
  { label: "Flooding in Nuevo León", r: { lat: 25.6, lon: -100.6, radius_km: 120 } },
  { label: "Ice storm, Ohio Valley", r: { lat: 40.3, lon: -84.5, radius_km: 280 } },
];

/** Longitude at the middle of the shortest arc holding every point (the opposite side of the
 * widest empty gap), so a chain spanning the Pacific is not cut at the map's edge. */
function centreLon(lons: number[]): number {
  if (lons.length < 2) return lons[0] ?? 0;
  const xs = [...lons].sort((a, b) => a - b);
  let gap = xs[0] + 360 - xs[xs.length - 1];
  let after = xs[0]; // the arc starts after the widest gap
  for (let i = 1; i < xs.length; i++)
    if (xs[i] - xs[i - 1] > gap) {
      gap = xs[i] - xs[i - 1];
      after = xs[i];
    }
  const mid = after + (360 - gap) / 2;
  return ((mid + 540) % 360) - 180;
}

const money = (v: number | null | undefined) => (v === null || v === undefined ? "—" : "$" + Math.round(v).toLocaleString());

/* ================================================================ map page */

export default function ChainMapPage() {
  const { data, error } = useLoad<ChainMap>("/api/chain/map");
  const [region, setRegion] = useState<Region | null>(null);
  const [days, setDays] = useState(14);
  const [radius, setRadius] = useState(200);
  const [showT2, setShowT2] = useState(true);
  const [focus, setFocus] = useState("all");
  const [picked, setPicked] = useState<{ kind: string; id: string } | null>(null);
  const [impact, setImpact] = useState<RegionImpact | null>(null);
  const [err, setErr] = useState<string | null>(null);
  // debounce a string: a fresh object every render would never settle and would re-request forever
  const reqKey = useDebounced(region ? JSON.stringify({ lat: region.lat, lon: region.lon, radius_km: radius, outage_days: days }) : "", 250);
  const svgRef = useRef<SVGSVGElement>(null);

  useEffect(() => {
    if (!reqKey) return setImpact(null);
    let live = true;
    api
      .post<RegionImpact>("/api/chain/region-impact", JSON.parse(reqKey))
      .then((r) => live && (setImpact(r), setErr(null)))
      .catch((e) => live && setErr(e.message));
    return () => {
      live = false;
    };
  }, [reqKey]);

  const proj = useMemo(() => {
    const pts: [number, number][] = [];
    for (const x of [...(data?.plants ?? []), ...(data?.sites ?? []), ...(data?.tier2 ?? [])]) if (x.lat !== null && x.lon !== null) pts.push([x.lon, x.lat]);
    const inFocus = (lon: number) => focus === "all" || (focus === "americas" ? lon < -25 : lon > 40);
    const shown = pts.filter((x) => inFocus(x[0]));
    const fitPts = shown.length ? shown : pts;
    const p = geoNaturalEarth1().rotate([-centreLon(pts.map((x) => x[0])), 0]);
    if (fitPts.length === 1) fitPts.push([fitPts[0][0] + 8, fitPts[0][1] + 5], [fitPts[0][0] - 8, fitPts[0][1] - 5]);
    pts.splice(0, pts.length, ...fitPts);
    if (pts.length) p.fitExtent([[40, 30], [W - 40, H - 30]], { type: "MultiPoint", coordinates: pts });
    else p.fitSize([W, H], COUNTRIES);
    return p;
  }, [data, focus]);
  const path = useMemo(() => geoPath(proj), [proj]);

  if (error) return <ErrorBox error={error} />;
  if (!data) return <Skeleton rows={10} />;

  const xy = (lon: number | null, lat: number | null) => (lon === null || lat === null ? null : proj([lon, lat]));
  const siteById = new Map(data.sites.map((s) => [s.id, s]));
  const plantById = new Map(data.plants.map((p) => [p.id, p]));
  const t2ByCode = new Map(data.tier2.map((t) => [t.code, t]));
  const hitSites = new Set(impact?.sites.map((s) => s.code));
  const hitT2 = new Set(impact?.tier2.map((t) => t.code));
  const indirect = new Set(impact?.indirect_sites);
  const hitPlants = new Set(impact?.plants.map((p) => p.code));

  const onMapClick = (e: React.MouseEvent<SVGSVGElement>) => {
    const svg = svgRef.current;
    if (!svg) return;
    const pt = svg.createSVGPoint();
    pt.x = e.clientX;
    pt.y = e.clientY;
    const p = pt.matrixTransform(svg.getScreenCTM()!.inverse());
    const ll = proj.invert?.([p.x, p.y]);
    if (!ll || Number.isNaN(ll[0])) return;
    setPicked(null);
    setRegion({ lat: +ll[1].toFixed(3), lon: +ll[0].toFixed(3), radius_km: radius, outage_days: days });
  };
  const line = (a: [number, number], b: [number, number]) => path({ type: "LineString", coordinates: [a, b] }) ?? "";
  const circle = region ? path(geoCircle().center([region.lon, region.lat]).radius(radius / 111.195)()) : null;

  const pickedInfo = (() => {
    if (!picked) return null;
    if (picked.kind === "site") {
      const s = siteById.get(Number(picked.id))!;
      return (
        <>
          <strong>
            <Link to={`/suppliers/${s.supplier_id}`}>{s.name}</Link>
          </strong>{" "}
          {s.incident && <Badge value="open incident" tone="red" />}
          <div className="muted small">
            Tier 1 · {s.supplier} · {s.city}, {s.country}
          </div>
          <div className="small">Supplies {s.parts.join(", ") || "nothing on the approved list"}</div>
          <div className="small">
            Tier-2 inputs:{" "}
            {data.tier2_links
              .filter((l) => l.site_id === s.id)
              .map((l) => `${t2ByCode.get(l.tier2_code)?.name} (${l.material})`)
              .join(", ") || "none recorded"}
          </div>
        </>
      );
    }
    if (picked.kind === "tier2") {
      const t = t2ByCode.get(picked.id)!;
      return (
        <>
          <strong>{t.name}</strong>
          <div className="muted small">
            Tier 2 · {t.city}, {t.country}
          </div>
          <div className="small">
            {t.materials.join(", ")} for {t.feeds.join(", ")}
          </div>
          {t.feeds.length > 1 && <div className="small" style={{ color: "var(--red)" }}>Feeds {t.feeds.length} tier-1 sites: one event here hits all of them.</div>}
        </>
      );
    }
    const p = plantById.get(Number(picked.id))!;
    return (
      <>
        <strong>{p.name}</strong>
        <div className="muted small">
          Your plant · {p.city}, {p.country}
        </div>
      </>
    );
  })();

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Supply chain map</h1>
          <p>Your plants, tier-1 supplier sites and their own suppliers (tier 2). Click anywhere on the map to see what an event there would hit.</p>
        </div>
      </div>
      {data.missing_location.length > 0 && <div className="note">Not on the map (no coordinates): {data.missing_location.join(", ")}. Add lat and lon in the sites, plants or tier2 import.</div>}
      <div className="map-tools">
        <span className="muted small">Try:</span>
        {PRESETS.map((p) => (
          <button
            key={p.label}
            className="small-btn"
            onClick={() => {
              setRadius(p.r.radius_km);
              setRegion({ ...p.r, outage_days: days });
              setPicked(null);
            }}
          >
            {p.label}
          </button>
        ))}
        <span className="spacer" />
        <Chips
          value={focus}
          onChange={(v) => setFocus(v || "all")}
          options={[
            { value: "all", label: "Whole chain" },
            { value: "americas", label: "Americas" },
            { value: "asia", label: "Asia-Pacific" },
          ]}
        />
        <label className="small">
          <input type="checkbox" checked={showT2} onChange={(e) => setShowT2(e.target.checked)} /> Show tier 2
        </label>
      </div>
      <div className="map-layout">
        <Card>
          <svg ref={svgRef} viewBox={`0 0 ${W} ${H}`} className="chain-map" onClick={onMapClick} role="img" aria-label="Supply chain map">
            <path d={path(geoGraticule10()) ?? ""} className="graticule" />
            <path d={path(COUNTRIES) ?? ""} className="land" />
            {circle && <path d={circle} className="region" />}
            {data.lanes.map((l) => {
              const s = siteById.get(l.site_id);
              const p = plantById.get(l.plant_id);
              if (!s || !p || s.lat === null || p.lat === null || s.lon === null || p.lon === null) return null;
              return <path key={`${l.site_id}-${l.plant_id}`} d={line([s.lon, s.lat], [p.lon, p.lat])} className={`lane ${l.role}`} />;
            })}
            {showT2 &&
              data.tier2_links.map((l, i) => {
                const t = t2ByCode.get(l.tier2_code);
                const s = siteById.get(l.site_id);
                if (!t || !s || t.lat === null || t.lon === null || s.lat === null || s.lon === null) return null;
                return <path key={i} d={line([t.lon, t.lat], [s.lon, s.lat])} className={`t2-link ${hitT2.has(t.code) ? "hit" : ""}`} />;
              })}
            {showT2 &&
              data.tier2.map((t) => {
                const p = xy(t.lon, t.lat);
                if (!p) return null;
                return (
                  <g key={t.code} transform={`translate(${p[0]},${p[1]})`} className={`node t2 ${hitT2.has(t.code) ? "hit" : ""} ${t.feeds.length > 1 ? "shared" : ""}`} onClick={(e) => (e.stopPropagation(), setPicked({ kind: "tier2", id: t.code }))}>
                    <rect x={-5} y={-5} width={10} height={10} transform="rotate(45)" />
                    <title>{`Tier 2: ${t.name}, ${t.city} — ${t.materials.join(", ")} for ${t.feeds.join(", ")}`}</title>
                  </g>
                );
              })}
            {data.sites.map((s) => {
              const p = xy(s.lon, s.lat);
              if (!p) return null;
              const cls = hitSites.has(s.code) ? "hit" : indirect.has(s.code) ? "indirect" : s.incident ? "incident" : "";
              return (
                <g key={s.code} transform={`translate(${p[0]},${p[1]})`} className={`node site ${cls}`} onClick={(e) => (e.stopPropagation(), setPicked({ kind: "site", id: String(s.id) }))}>
                  <circle r={6} />
                  <text x={8} y={4}>{s.code}</text>
                  <title>{`${s.name} (${s.supplier}) — ${s.parts.join(", ")}`}</title>
                </g>
              );
            })}
            {data.plants.map((pl) => {
              const p = xy(pl.lon, pl.lat);
              if (!p) return null;
              return (
                <g key={pl.code} transform={`translate(${p[0]},${p[1]})`} className={`node plant ${hitPlants.has(pl.code) ? "hit" : ""}`} onClick={(e) => (e.stopPropagation(), setPicked({ kind: "plant", id: String(pl.id) }))}>
                  <rect x={-7} y={-7} width={14} height={14} />
                  <text x={10} y={4}>{pl.code}</text>
                  <title>{`Your plant: ${pl.name}`}</title>
                </g>
              );
            })}
          </svg>
          <div className="map-legend small muted">
            <span><i className="lg plant" /> your plant</span>
            <span><i className="lg site" /> tier-1 site</span>
            <span><i className="lg t2" /> tier-2 company</span>
            <span><i className="lg incident" /> open incident</span>
            <span><i className="lg line" /> primary lane</span>
            <span><i className="lg line alt" /> alternate lane</span>
          </div>
        </Card>
        <div className="map-side">
          {pickedInfo && <Card title="Selected">{pickedInfo}</Card>}
          <Card title={<>Region event <Help text="Draw an area where something happens (storm, flood, strike, quake). Sources inside it, or relying on a tier-2 company inside it, are treated as down for the outage length. Nothing is saved." /></>}>
            {!region ? (
              <p className="muted small">Click the map or pick an example above.</p>
            ) : (
              <>
                <div className="small muted">
                  Centre {region.lat.toFixed(2)}, {region.lon.toFixed(2)}{" "}
                  <button className="small-btn" onClick={() => setRegion(null)}>
                    Clear
                  </button>
                </div>
                <label className="field">
                  <span>Radius: {radius} km</span>
                  <input type="range" min={25} max={1500} step={25} value={radius} onChange={(e) => setRadius(Number(e.target.value))} aria-label="Radius in km" />
                </label>
                <label className="field">
                  <span>Outage length (days)</span>
                  <input type="number" min={1} max={120} value={days} onChange={(e) => setDays(Math.max(1, Math.min(120, Number(e.target.value) || 1)))} aria-label="Outage days" />
                </label>
              </>
            )}
            <ErrorBox error={err} />
          </Card>
        </div>
      </div>
      {region && impact && <RegionResult r={impact} />}
    </>
  );
}

function RegionResult({ r }: { r: RegionImpact }) {
  const short = r.affected.filter((a) => !a.covered);
  if (!r.sites.length && !r.tier2.length && !r.plants.length)
    return (
      <Card>
        <Empty icon="○" title="Nothing in this area">
          No plant, tier-1 site or tier-2 company with known coordinates is inside it.
        </Empty>
      </Card>
    );
  return (
    <>
      <div className="stats">
        <Stat label="Tier-1 sites inside" value={r.sites.length} sub={r.sites.map((s) => s.code).join(", ") || "—"} />
        <Stat label="Tier-2 inside" value={r.tier2.length} sub={r.tier2.map((t) => t.name).join(", ") || "—"} tone={r.tier2.length ? "amber" : ""} />
        <Stat label="Hit through tier 2" value={r.indirect_sites.length} sub={r.indirect_sites.join(", ") || "—"} tone={r.indirect_sites.length ? "amber" : ""} />
        <Stat label="Parts that run short" value={short.length} sub={`of ${r.affected.length} touched`} tone={short.length ? "red" : "green"} />
        <Stat label="Finished units lost" value={fmt.n(r.impact.finished_units_short)} sub={`over ${r.outage_days} days`} tone={r.impact.finished_units_short ? "red" : ""} />
        <Stat label="Revenue at risk" value={money(r.impact.revenue_at_risk)} tone={r.impact.revenue_at_risk ? "red" : ""} />
      </div>
      <div className="grid2">
        <Card title="Parts touched">
          {r.affected.length === 0 ? (
            <p className="muted small">No approved source depends on anything inside the area.</p>
          ) : (
            <div className="table-wrap">
              <table className="dense">
                <thead>
                  <tr>
                    <th>Part @ plant</th>
                    <th>Why</th>
                    <th>Cover</th>
                    <th>Outcome</th>
                  </tr>
                </thead>
                <tbody>
                  {r.affected.map((a) => (
                    <tr key={`${a.part_id}-${a.plant_id}`} className={a.covered ? "" : "row-late"}>
                      <td>
                        <Link to={`/parts/${a.part_id}?plant=${a.plant_id}`}>{a.part_number}</Link> @ {a.plant_code} <Badge value={a.criticality} />
                      </td>
                      <td className="small">
                        {a.hit_sources.map((h) => (
                          <div key={h.site_code}>{h.why}</div>
                        ))}
                      </td>
                      <td className="small">{a.days_of_cover === null ? "unknown" : `${a.days_of_cover} days`}</td>
                      <td className="small">
                        {a.covered ? (
                          <Badge value={`covered by ${a.covered_by.join(", ")}`} tone="green" />
                        ) : a.part_units_short ? (
                          <>
                            <Badge value={`${fmt.n(a.part_units_short)} short`} tone="red" /> after stock runs out ({a.gap_days} days uncovered)
                          </>
                        ) : (
                          <Badge value="stock lasts" tone="green" />
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
        <CustomersCard d={r.impact} empty="No customer loses product: every touched part is covered or has enough stock." />
      </div>
      <p className="muted small">{r.basis}</p>
    </>
  );
}

/* ================================================================ shared cards */

export function CustomersCard({
  d,
  title = "Customers and products hit",
  empty,
  cols = {},
}: {
  d: Downstream;
  title?: string;
  empty?: string;
  cols?: { units?: string; revenue?: string; from?: string };
}) {
  const hit = d.products.filter((p) => p.finished_units_short);
  return (
    <Card title={title}>
      {hit.length === 0 ? (
        <p className="muted small">{empty ?? "No finished product runs short."}</p>
      ) : (
        <>
          <div className="table-wrap">
            <table className="dense">
              <thead>
                <tr>
                  <th>Customer</th>
                  <th>Products</th>
                  <th className="num">{cols.units ?? "Units short"}</th>
                  <th className="num">{cols.revenue ?? "Revenue at risk"}</th>
                  <th>{cols.from ?? "From"}</th>
                </tr>
              </thead>
              <tbody>
                {d.customers
                  .filter((c) => c.finished_units_short)
                  .map((c) => (
                    <tr key={c.customer}>
                      <td>
                        <strong>{c.customer}</strong>
                      </td>
                      <td className="small">
                        {hit
                          .filter((p) => (p.customer || "(no customer)") === c.customer)
                          .map((p) => `${p.code} ${fmt.n(p.finished_units_short)}`)
                          .join(" · ")}
                      </td>
                      <td className="num">{fmt.n(c.finished_units_short)}</td>
                      <td className="num">{c.revenue_unknown ? "unknown" : money(c.revenue_at_risk)}</td>
                      <td className="small">{fmt.date(c.first_affected)}</td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        </>
      )}
      {d.flags.map((f) => (
        <div key={f} className="muted small">
          ⚠ {f}
        </div>
      ))}
    </Card>
  );
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function PartChainCard({ chain }: { chain: any }) {
  const e = chain.exposure;
  return (
    <Card title={<>Products, customers and tier 2 <Help term="downstream" /></>}>
      {e.products.length === 0 ? (
        <p className="muted small">No product built at this plant uses this part (no bill of materials line), so customer impact is unknown.</p>
      ) : (
        <>
          <div className="stats">
            <Stat label="Products using it" value={e.products.length} sub={e.products.map((p: any) => `${p.code} ×${p.qty_per}`).join(" · ")} />
            <Stat label="Customers" value={e.customers.length} sub={e.customers.join(", ")} />
            <Stat label="Revenue per day it carries" value={e.revenue_per_day_unknown ? "unknown" : money(e.revenue_per_day)} />
            <Stat label="Days of cover" value={e.days_of_cover ?? "—"} sub={e.demand_per_day ? `${fmt.n(e.usable_qty)} usable ÷ ${fmt.n(e.demand_per_day, 1)}/day` : "no demand"} tone={e.days_of_cover !== null && e.days_of_cover < 7 ? "amber" : ""} />
          </div>
          {chain.downstream.finished_units_short > 0 ? (
            <CustomersCard d={chain.downstream} title="Current plan: who goes short" />
          ) : (
            <p className="small">
              <Badge value="no customer impact" tone="green" /> The current plan covers demand over the horizon.
            </p>
          )}
        </>
      )}
      <h4 className="sub-h">Tier-2 inputs of the sources</h4>
      {chain.tier2.length === 0 ? (
        <p className="muted small">None recorded. Import them with the tier2 template.</p>
      ) : (
        <table className="dense">
          <tbody>
            {chain.tier2.map((x: any) => (
              <tr key={x.id}>
                <td>{x.site_code}</td>
                <td>
                  {x.tier2_name} <span className="muted small">{x.city}, {x.country}</span>
                </td>
                <td className="small">{x.material}</td>
                <td>{x.verified ? <Badge value="verified" tone="green" /> : <Badge value="assumed" tone="amber" />}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function Tier2Card({ rows }: { rows: any[] }) {
  return (
    <Card title={<>Their suppliers (tier 2) <Help text="Who this supplier buys critical inputs from. The same tier-2 company behind several of your sources is a hidden single point of failure." /></>}>
      {rows.length === 0 ? (
        <p className="muted small">No tier-2 suppliers recorded. Ask the supplier and import them with the tier2 template.</p>
      ) : (
        <div className="table-wrap">
          <table className="dense">
            <thead>
              <tr>
                <th>Site</th>
                <th>Tier-2 company</th>
                <th>Material</th>
                <th>For part</th>
                <th className="num">Share</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {rows.map((x) => (
                <tr key={x.id}>
                  <td>{x.site_code}</td>
                  <td>
                    {x.tier2_name} <span className="muted small">{x.city}, {x.country}</span>
                  </td>
                  <td>{x.material}</td>
                  <td>{x.part_number ?? "all parts"}</td>
                  <td className="num">{x.share_pct === null ? "—" : `${x.share_pct}%`}</td>
                  <td>{x.verified ? <Badge value="verified" tone="green" /> : <Badge value="assumed" tone="amber" />}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

/* ================================================================ single points of failure */

const FLAG_TONE: Record<string, string> = {
  no_ready_source: "red",
  sole_source: "red",
  single_source: "red",
  shared_tier2: "red",
  single_supplier: "amber",
  single_country: "amber",
  compliance_blocked: "red",
};

export function SinglePointsPage() {
  const { data, error } = useLoad<SinglePoints>("/api/chain/single-points");
  const [flag, setFlag] = useState("");
  const rows = (data?.items ?? []).filter((r) => (flag ? r.flags.some((f) => f.key === flag) : r.flags.length > 0));
  const sevOrder: Record<string, number> = { high: 0, medium: 1, low: 2, none: 3 };
  const { sorted, th } = useSort(rows, undefined, { severity: (r) => sevOrder[r.severity], revenue_per_day: (r) => -(r.revenue_per_day ?? 0) });
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Skeleton rows={8} />;
  const c = data.counts;
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Single points of failure</h1>
          <p>
            Parts whose supply hangs on one source, one supplier, one country, or one tier-2 company that every source shares. A <strong>sole source</strong>{" "}
            means no other supplier can make the part; a <strong>single source</strong> means only one is approved today, by choice. They need different
            fixes. Worst first: criticality, then how much revenue the part carries.
          </p>
        </div>
      </div>
      <div className="stats">
        <Stat label="Parts at risk" value={`${data.at_risk} / ${data.items.length}`} sub="part × plant with a flag" tone={data.at_risk ? "red" : "green"} />
        <Stat label="High severity" value={data.items.filter((r) => r.severity === "high").length} tone="red" />
        <Stat label="Revenue per day on high-severity parts" value={money(data.revenue_per_day_exposed)} />
        <Stat label="Hidden shared tier 2" value={c.shared_tier2 ?? 0} sub="looks dual-sourced, isn't" tone={c.shared_tier2 ? "red" : ""} />
      </div>
      <div className="filters">
        <Chips
          value={flag}
          onChange={setFlag}
          options={[
            { value: "", label: "All flagged", count: data.at_risk },
            { value: "sole_source", label: "Sole source", count: c.sole_source ?? 0, tone: "red" },
            { value: "single_source", label: "Single source", count: c.single_source ?? 0 },
            { value: "shared_tier2", label: "Shared tier-2", count: c.shared_tier2 ?? 0, tone: "red" },
            { value: "single_supplier", label: "One supplier", count: c.single_supplier ?? 0 },
            { value: "single_country", label: "One country", count: c.single_country ?? 0 },
            { value: "no_ready_source", label: "No approved source", count: c.no_ready_source ?? 0 },
          ]}
        />
      </div>
      <Card>
        {sorted.length === 0 ? (
          <Empty icon="✓" title="No single points of failure here" />
        ) : (
          <div className="table-wrap">
            <table className="spof-table">
              <thead>
                <tr>
                  {th("part_number", "Part @ plant")}
                  {th("severity", "Severity")}
                  <th>Why</th>
                  <th>Sources → tier 2</th>
                  <th>Products / customers</th>
                  {th("revenue_per_day", "Revenue / day", "num")}
                  {th("days_of_cover", "Cover", "num")}
                </tr>
              </thead>
              <tbody>
                {sorted.map((r) => (
                  <tr key={`${r.part_id}-${r.plant_id}`}>
                    <td>
                      <span className="nowrap">
                        <Link to={`/parts/${r.part_id}?plant=${r.plant_id}`}>{r.part_number}</Link> @ {r.plant_code}
                      </span>{" "}
                      <Badge value={r.criticality} />
                      <div className="muted small">{r.description}</div>
                    </td>
                    <td>
                      <Badge value={r.severity} tone={r.severity === "high" ? "red" : r.severity === "medium" ? "amber" : "gray"} />
                    </td>
                    <td className="small">
                      {r.flags.map((f) => (
                        <div key={f.key} style={{ marginBottom: 4 }}>
                          <Badge value={f.label} tone={FLAG_TONE[f.key]} /> {f.detail}
                        </div>
                      ))}
                      {r.mitigation && <div className="muted">→ {r.mitigation}</div>}
                    </td>
                    <td className="small">
                      {r.sources.map((s) => (
                        <div key={s.site_code}>
                          {s.site_code} <span className="muted">({s.role}, {s.approval_status})</span>
                          {s.tier2.length > 0 && <> → {s.tier2.map((t) => <span key={t} className={r.shared_tier2.includes(t) ? "shared-t2" : ""}>{t} </span>)}</>}
                        </div>
                      ))}
                      {r.tier2_unknown_sites.length > 0 && <div className="muted">tier 2 unknown for {r.tier2_unknown_sites.join(", ")}</div>}
                    </td>
                    <td className="small">
                      {r.products.join(", ") || "—"}
                      <div className="muted">{r.customers.join(", ")}</div>
                    </td>
                    <td className="num">{money(r.revenue_per_day)}</td>
                    <td className="num">{r.days_of_cover === null ? "—" : `${r.days_of_cover} d`}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  );
}
