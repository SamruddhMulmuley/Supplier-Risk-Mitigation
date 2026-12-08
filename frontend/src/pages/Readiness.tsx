import { Link } from "react-router-dom";
import { fmt } from "../api";
import { Badge, Card, ErrorBox, useLoad } from "../components";
import { Help, Skeleton, useSort } from "../ui";

export default function ReadinessPage() {
  const { data, error } = useLoad<any[]>("/api/backup-readiness/critical");
  const rank: Record<string, number> = { gap: 0, unknown: 1, "no backup": 2, covered: 3, "no shortage in horizon": 4 };
  const { sorted, th } = useSort(data ?? [], { key: "status" }, { status: (r: any) => rank[r.status] ?? 5 });
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Backup Readiness</h1>
          <p>
            For every criticality-A part at each plant: if the primary site stopped today, would the backup recover supply before stock runs out? A gap
            exists when Time-to-Recover is longer than Time-to-Survive. Open a part for the inputs (verified or assumed) and what would close the gap.
          </p>
        </div>
      </div>
      <ErrorBox error={error} />
      <Card>
        <table>
          <thead>
            <tr>
              {th("part_number", "Part")}
              {th("plant_code", "Plant")}
              <th>Primary</th>
              <th>Backup</th>
              {th("status", "Status")}
              {th(
                "time_to_survive_days",
                <>
                  Time-to-Survive <Help term="tts" />
                </>,
              )}
              {th(
                "time_to_recover_days",
                <>
                  Time-to-Recover <Help term="ttr" />
                </>,
              )}
              {th(
                "uncovered_days",
                <>
                  Gap (days) <Help term="uncovered" />
                </>,
                "num",
              )}
              <th>Gating constraint</th>
              {th("units_short_before_backup", "Units short", "num")}
            </tr>
          </thead>
          <tbody>
            {!data && (
              <tr>
                <td colSpan={10}>
                  <Skeleton />
                </td>
              </tr>
            )}
            {sorted.map((r: any, i: number) => (
              <tr key={i} className={r.status === "gap" ? "row-short" : ""}>
                <td>
                  <Link to={`/parts/${r.part_id}?plant=${r.plant_id}`}>{r.part_number}</Link>
                </td>
                <td className="nowrap">{r.plant_code}</td>
                <td>{r.primary_site}</td>
                <td>
                  {r.site_code ?? "—"} {r.compliance_blocked && <Badge value="blocked supplier" tone="red" />}
                </td>
                <td>
                  <Badge value={r.status} />
                </td>
                <td>
                  {r.time_to_survive_days !== null && r.time_to_survive_days !== undefined ? (
                    <>
                      <strong>{fmt.plural(r.time_to_survive_days, "day")}</strong>
                      <div className="muted small">runs out {fmt.date(r.first_uncovered_date)}</div>
                    </>
                  ) : r.status === "no backup" ? (
                    "—"
                  ) : (
                    <span className="muted">beyond the horizon</span>
                  )}
                </td>
                <td>
                  {r.time_to_recover_days !== null && r.time_to_recover_days !== undefined ? (
                    <>
                      <strong>{fmt.plural(r.time_to_recover_days, "day")}</strong>
                      <div className="muted small">backup usable {fmt.date(r.earliest_backup_usable_date)}</div>
                    </>
                  ) : r.status === "unknown" ? (
                    <Badge value="unknown" />
                  ) : (
                    "—"
                  )}
                </td>
                <td className="num">{r.uncovered_days ? <strong className="red-text">{r.uncovered_days}</strong> : r.uncovered_days ?? "—"}</td>
                <td>{r.gating_constraint ?? "—"}</td>
                <td className="num">{r.units_short_before_backup ? fmt.n(r.units_short_before_backup) : ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </>
  );
}
