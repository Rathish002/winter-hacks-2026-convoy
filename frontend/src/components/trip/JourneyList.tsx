import type { LiveJourney, Mode } from "@contracts/types";
import { formatIstDateTime, formatIstTime } from "../../utils/format";
import { StatusPill } from "../StatusPill";

interface JourneyListProps {
  meetupTargetEpoch: number;
  journeys: LiveJourney[];
}

const MODE_ICON: Record<Mode, string> = {
  flight: "✈",
  train: "🚆",
  bus: "🚌",
};

export function JourneyList({ meetupTargetEpoch, journeys }: JourneyListProps) {
  return (
    <section className="stack-md">
      <div className="info-banner row-between">
        <strong>Meetup: {formatIstDateTime(meetupTargetEpoch)} IST</strong>
        <span className="muted">{journeys.length} travellers</span>
      </div>

      <div className="journey-grid">
        {journeys.map((j) => {
          const etaLabel =
            j.etaEpoch !== null && j.estimate !== null
              ? `ETA ${formatIstTime(j.etaEpoch)} ± ${j.estimate.sdMin} min`
              : `Scheduled ${formatIstDateTime(j.scheduledArrive)} IST`;

          const staleness = j.estimate?.stalenessMin ?? null;
          const isStale = staleness !== null && staleness > 30;
          const pMissPct = j.pMiss !== null ? `${Math.round(j.pMiss * 100)}%` : "—";

          return (
            <article key={j.memberId} className="card stack-sm" style={{ padding: "16px" }}>
              <div className="row-between">
                <div>
                  <strong>
                    {MODE_ICON[j.mode]} {j.name}
                  </strong>{" "}
                  <span className="muted">({j.origin})</span>
                </div>
                <StatusPill status={j.status} />
              </div>

              <div style={{ fontWeight: 600 }}>{etaLabel}</div>

              <div className="row-between" style={{ fontSize: "0.88rem" }}>
                <span className={isStale ? "stale-warn" : "muted"}>
                  {staleness !== null ? `last update ${staleness} min ago` : "no live estimate yet"}
                </span>
                <span>
                  P(miss): <strong>{pMissPct}</strong>
                </span>
              </div>

              <div className="muted" style={{ fontSize: "0.82rem" }}>
                {j.lastSignal ? (
                  <>
                    Last signal: {j.lastSignal.type}
                    {j.lastSignal.status ? ` (${j.lastSignal.status})` : ""} at{" "}
                    {formatIstTime(j.lastSignal.ts)} IST
                  </>
                ) : (
                  "No signals yet"
                )}
              </div>
            </article>
          );
        })}
      </div>
    </section>
  );
}
