import type { Mode, OptionSource, Plan } from "@contracts/types";
import { formatInr, formatIstDateTime } from "../../utils/format";
import { PlanTimeline } from "./PlanTimeline";

interface PlanDetailProps {
  plan: Plan;
  memberNames: Map<string, string>;
}

const MODE_ICON: Record<Mode, string> = {
  flight: "✈",
  train: "🚆",
  bus: "🚌",
};

function fogChip(fogExposure: number): { label: string; className: string } {
  if (fogExposure >= 0.6) {
    return { label: "High", className: "pill pill-red" };
  }
  if (fogExposure >= 0.3) {
    return { label: "Medium", className: "pill pill-amber" };
  }
  return { label: "Low", className: "pill pill-green" };
}

/** v2.4: where the journey's data comes from (real API, real timetable with estimated fare, or mock). */
function sourceChip(source: OptionSource | undefined): { label: string; title: string; className: string } {
  if (source === "api") {
    return { label: "live fare", title: "Real schedule and fare from the flights API", className: "pill pill-green" };
  }
  if (source === "timetable") {
    return { label: "fare est.", title: "Real train timetable (datameet); fare estimated", className: "pill pill-amber" };
  }
  return { label: "MOCK", title: "Sample data: no public API for this journey", className: "pill pill-red" };
}

export function PlanDetail({ plan, memberNames }: PlanDetailProps) {
  const entries = Object.entries(plan.legs).sort((a, b) => a[1].arrive - b[1].arrive);

  return (
    <section className="card stack-md">
      <div className="row-between">
        <h2 style={{ textTransform: "capitalize" }}>{plan.label} plan breakdown</h2>
        <span className="muted">Target: {formatIstDateTime(plan.target)} IST</span>
      </div>

      <PlanTimeline plan={plan} memberNames={memberNames} />

      <div className="table-scroll">
        <table className="plan-table">
          <thead>
            <tr>
              <th>Member</th>
              <th>Mode</th>
              <th>Depart → Arrive (IST)</th>
              <th>Price</th>
              <th>Arrival point</th>
              <th>Fog risk</th>
            </tr>
          </thead>
          <tbody>
            {entries.map(([memberId, leg]) => {
              const name = memberNames.get(memberId) ?? memberId;
              const fog = fogChip(leg.risk.fogExposure);
              return (
                <tr key={memberId}>
                  <td>
                    <strong>{name}</strong>{" "}
                    <span className="muted">({leg.origin})</span>
                  </td>
                  <td>
                    <span aria-label={leg.mode} title={leg.mode}>
                      {MODE_ICON[leg.mode]} {leg.mode}
                    </span>
                  </td>
                  <td>
                    {formatIstDateTime(leg.depart)} → {formatIstDateTime(leg.arrive)}
                  </td>
                  <td>
                    {formatInr(leg.price)}{" "}
                    <span className={sourceChip(leg.source).className} title={sourceChip(leg.source).title}>
                      {sourceChip(leg.source).label}
                    </span>
                  </td>
                  <td>{leg.arrivalPoint}</td>
                  <td>
                    <span className={fog.className}>{fog.label}</span>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}
