import type { Offer, PlanSet, Relaxation, VoteChoice } from "@contracts/types";
import { formatDuration, formatInr } from "../../utils/format";
import { Button } from "../Button";

const RELAX_TEXT: Record<Relaxation, string> = {
  noOvernight: "overnight travel",
  "budget+15%": "a 15% higher budget",
  "modes+flight": "flying",
  "modes+bus": "taking a bus",
  "modes+train": "taking a train",
};

interface OfferListProps {
  planSet: PlanSet;
  memberNames: Map<string, string>;
  disabled: boolean;
  onVote: (choice: VoteChoice) => void;
}

function formatGain(gain: Offer["gain"]): string {
  if (typeof gain === "number") {
    return `improves the plan by ${gain} points`;
  }
  return gain;
}

export function OfferList({ planSet, memberNames, disabled, onVote }: OfferListProps) {
  const blockedNames = planSet.blocked.map((id) => memberNames.get(id) ?? id);

  return (
    <div className="stack-md">
      {blockedNames.length > 0 ? (
        <section className="card stack-sm">
          <h2>No plan fits everyone yet</h2>
          {blockedNames.map((name) => (
            <p key={name} style={{ margin: 0 }}>
              No option fits <strong>{name}</strong>&apos;s constraints yet.
            </p>
          ))}
        </section>
      ) : null}

      {planSet.offers.length === 0 ? (
        <section className="card">
          <p className="muted" style={{ margin: 0 }}>
            No single concession unlocks a group plan. Ask a member to widen their dates or budget.
          </p>
        </section>
      ) : (
        planSet.offers.map((offer, idx) => {
          const memberName = memberNames.get(offer.member) ?? offer.member;
          const concessionLabel = RELAX_TEXT[offer.concession] ?? offer.concession;
          const onTimePct = Math.round(offer.plan.risk.pAllByTarget * 100);

          return (
            <section key={`${offer.member}-${offer.concession}-${idx}`} className="card stack-md">
              <div>
                <h2 style={{ fontSize: "1.1rem" }}>
                  If <strong>{memberName}</strong> accepts <strong>{concessionLabel}</strong>, everyone can meet
                </h2>
                <p className="muted" style={{ margin: "4px 0 0" }}>
                  {formatGain(offer.gain)}
                  {offer.compensationPerOther !== null && offer.compensationPerOther > 0
                    ? ` · others chip in ${formatInr(offer.compensationPerOther)} each`
                    : ""}
                </p>
              </div>

              <div className="info-banner metric-grid">
                <div>
                  <span className="metric-label">Arrival spread</span>
                  <strong>{formatDuration(offer.plan.window.span)}</strong>
                </div>
                <div>
                  <span className="metric-label">Total group cost</span>
                  <strong>{formatInr(offer.plan.totalCost)}</strong>
                </div>
                <div>
                  <span className="metric-label">On-time chance</span>
                  <strong>{onTimePct}%</strong>
                </div>
                <div>
                  <span className="metric-label">Worst-off member</span>
                  <strong>{memberNames.get(offer.plan.fair.worstOff) ?? offer.plan.fair.worstOff}</strong>
                </div>
              </div>

              <div className="row-wrap">
                <Button
                  variant="primary"
                  disabled={disabled}
                  onClick={() => onVote(`offer:${idx}`)}
                >
                  Accept this
                </Button>
                <Button variant="danger" disabled={disabled} onClick={() => onVote("veto")}>
                  Veto
                </Button>
              </div>
            </section>
          );
        })
      )}
    </div>
  );
}
