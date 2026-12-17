import type { Plan } from "@contracts/types";
import { formatDuration, formatInr } from "../../utils/format";

interface PlanCardProps {
  plan: Plan;
  selected: boolean;
  memberNames: Map<string, string>;
  onSelect: () => void;
}

const PLAN_TITLES: Record<Plan["label"], string> = {
  tightest: "Tightest",
  cheapest: "Cheapest",
  safest: "Safest",
  fairest: "Fairest",
};

export function PlanCard({ plan, selected, memberNames, onSelect }: PlanCardProps) {
  const spreadHours = (plan.window.span / 3600).toFixed(1);
  const onTimePct = Math.round(plan.risk.pAllByTarget * 100);
  const expectedWait =
    plan.risk.expectedWaitMin !== null ? formatDuration(plan.risk.expectedWaitMin * 60) : "—";
  const worstOff = memberNames.get(plan.fair.worstOff) ?? plan.fair.worstOff;

  return (
    <button
      type="button"
      className={`plan-card ${selected ? "is-selected" : ""}`.trim()}
      aria-pressed={selected}
      onClick={onSelect}
    >
      <div className="row-between">
        <strong style={{ fontSize: "1.05rem" }}>{PLAN_TITLES[plan.label]}</strong>
        {plan.label === "safest" ? <span className="pill pill-green">Best for winter</span> : null}
      </div>

      <div className="metric-grid">
        <div>
          <span className="metric-label">Arrival spread</span>
          <strong>{spreadHours} h</strong>
        </div>
        <div>
          <span className="metric-label">Total cost</span>
          <strong>{formatInr(plan.totalCost)}</strong>
        </div>
        <div>
          <span className="metric-label">P(everyone on time)</span>
          <strong>{onTimePct}%</strong>
        </div>
        <div>
          <span className="metric-label">Expected wait</span>
          <strong>{expectedWait}</strong>
        </div>
      </div>

      <div className="muted" style={{ fontSize: "0.82rem" }}>
        Worst-off: <strong>{worstOff}</strong>
      </div>
    </button>
  );
}
