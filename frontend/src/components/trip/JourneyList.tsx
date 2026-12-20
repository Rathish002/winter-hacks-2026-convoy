import hubsData from "@contracts/hubs.json";
import type { FogPoint, FogSource, LiveJourney, Mode } from "@contracts/types";
import { formatIstDateTime, formatIstTime, formatSignedDelay } from "../../utils/format";
import { StatusPill } from "../StatusPill";

interface JourneyListProps {
  journeys: LiveJourney[];
  nowEpoch: number;
  currentMemberId?: string;
}

const MODE_ICON: Record<Mode, string> = {
  flight: "✈",
  train: "🚆",
  bus: "🚌",
};

const SOURCE_LABEL: Record<FogSource, string> = {
  metar: "live obs",
  forecast: "forecast",
  baseline: "baseline",
  demo: "demo",
};

const CHECKIN_LABEL: Record<string, string> = {
  moving: "🟢 moving",
  crawling: "🐢 crawling",
  stuck: "🛑 stuck",
};

const SIGNAL_LABEL: Record<string, string> = {
  gps: "📍 location ping",
  checkin: "check-in",
  official: "📢 official status",
  arrived: "🏁 arrived",
  cancelled: "✕ cancelled",
};

function fogChip(fog: number): { label: string; className: string } {
  if (fog >= 0.8) {
    return { label: "dense", className: "pill pill-red" };
  }
  if (fog >= 0.4) {
    return { label: "moderate", className: "pill pill-amber" };
  }
  return { label: "clear", className: "pill pill-green" };
}

/** Same thresholds as the map colours, so a card and its map marker always agree. */
export function riskTone(j: LiveJourney): { tone: "green" | "amber" | "red"; label: string } {
  if (j.status === "ARRIVED") {
    return { tone: "green", label: "Arrived" };
  }
  if (j.status === "CANCELLED") {
    return { tone: "red", label: "Cancelled" };
  }
  if (j.pMiss === null || j.pMiss < 0.3) {
    return { tone: "green", label: "On track" };
  }
  if (j.pMiss < 0.6) {
    return { tone: "amber", label: "Watch" };
  }
  return { tone: "red", label: "At risk" };
}

function hubDisplayName(code: string): string {
  for (const route of Object.values(hubsData.routes)) {
    const found = route.find((h) => h.code === code);
    if (found) {
      return found.name.replace(/\s+Jn$/i, "");
    }
  }
  return code;
}

function agoLabel(ts: number, nowEpoch: number): string {
  const min = Math.max(0, Math.round((nowEpoch - ts) / 60));
  if (min < 1) {
    return "just now";
  }
  if (min < 60) {
    return `${min} min ago`;
  }
  return `${Math.floor(min / 60)} h ${min % 60} m ago`;
}

function renderFogAhead(fogAhead: FogPoint[] | undefined) {
  if (!fogAhead || fogAhead.length === 0) {
    return null;
  }
  const worst = fogAhead.reduce((m, fp) => Math.max(m, fp.fog), 0);
  const worstChip = fogChip(worst);
  return (
    <details className="fog-details">
      <summary>
        Fog ahead · {fogAhead.length} hub{fogAhead.length === 1 ? "" : "s"} ·{" "}
        <span className={worstChip.className}>worst: {worstChip.label}</span>
      </summary>
      <div className="fog-strip">
        {fogAhead.map((fp) => {
          const chip = fogChip(fp.fog);
          return (
            <span key={`${fp.hub}-${fp.at}`} className="fog-node">
              <span>
                <strong>{fp.name ?? hubDisplayName(fp.hub)}</strong> {formatIstTime(fp.at)}
              </span>
              <span className={chip.className}>{chip.label}</span>
              <span className="fog-source">{SOURCE_LABEL[fp.source]}</span>
            </span>
          );
        })}
      </div>
    </details>
  );
}

/** Share of the journey done: 0 at departure, 1 at the (estimated) arrival. */
function progressOf(j: LiveJourney, nowEpoch: number): number {
  if (j.status === "ARRIVED") {
    return 1;
  }
  const end = j.etaEpoch ?? j.scheduledArrive;
  if (end <= j.depart) {
    return nowEpoch >= end ? 1 : 0;
  }
  return Math.min(1, Math.max(0, (nowEpoch - j.depart) / (end - j.depart)));
}

export function JourneyList({ journeys, nowEpoch, currentMemberId }: JourneyListProps) {
  // Riskiest traveller first, so the person who needs attention is at the top.
  const ordered = [...journeys].sort((a, b) => (b.pMiss ?? -1) - (a.pMiss ?? -1));

  return (
    <section className="traveller-list" aria-label="Travellers">
      {ordered.map((j) => {
        const risk = riskTone(j);
        const isMe = j.memberId === currentMemberId;
        const progress = progressOf(j, nowEpoch);
        const end = j.etaEpoch ?? j.scheduledArrive;
        const sd = j.forecast?.sdMin ?? j.estimate?.sdMin ?? null;
        const staleness = j.estimate?.stalenessMin ?? null;
        const isStale = staleness !== null && staleness > 30;
        const pMissPct = j.pMiss !== null ? `${Math.round(j.pMiss * 100)}%` : "—";
        const notStarted = nowEpoch < j.depart && j.status !== "ARRIVED";

        return (
          <article
            key={j.memberId}
            className={`traveller-card tone-${risk.tone}${isMe ? " is-me" : ""}`}
          >
            <div className="traveller-head">
              <span className={`traveller-avatar tone-${risk.tone}`} aria-hidden>
                {MODE_ICON[j.mode]}
              </span>
              <div className="traveller-name">
                <strong>{j.name}</strong>
                {isMe ? <span className="you-tag">you</span> : null}
                <span className="muted">
                  {j.origin} → GOA · {j.mode}
                </span>
              </div>
              <div className="traveller-badges">
                <span className={`risk-badge tone-${risk.tone}`}>
                  {risk.label} · {pMissPct}
                </span>
                <StatusPill status={j.status} />
              </div>
            </div>

            <div className="progress-track" aria-label={`${Math.round(progress * 100)}% of journey done`}>
              <div className={`progress-fill tone-${risk.tone}`} style={{ width: `${progress * 100}%` }} />
              <span className="progress-icon" style={{ left: `${progress * 100}%` }} aria-hidden>
                {MODE_ICON[j.mode]}
              </span>
            </div>
            <div className="progress-labels">
              <span>
                {notStarted ? "Departs " : "Left "}
                {formatIstTime(j.depart)}
              </span>
              <span>
                {j.etaEpoch !== null && sd !== null ? (
                  <>
                    ETA <strong>{formatIstTime(end)}</strong> ± {sd} min
                  </>
                ) : (
                  <>Due {formatIstDateTime(j.scheduledArrive)}</>
                )}
              </span>
            </div>

            {j.estimate ? (
              <div className="delay-row">
                <span className="delay-chip">
                  Now <strong>{formatSignedDelay(j.estimate.delayMin)}</strong>
                </span>
                {j.forecast ? (
                  <span className="delay-chip">
                    At Goa{" "}
                    <strong>
                      {formatSignedDelay(j.forecast.delayMin)} ± {j.forecast.sdMin} m
                    </strong>
                  </span>
                ) : null}
                {j.nextHub ? (
                  <span className="delay-chip">
                    Next: {j.fogAhead?.find((fp) => fp.hub === j.nextHub)?.name ?? hubDisplayName(j.nextHub)}
                  </span>
                ) : null}
              </div>
            ) : null}

            <div className="signal-row">
              {j.lastSignal ? (
                <span>
                  {j.lastSignal.status
                    ? CHECKIN_LABEL[j.lastSignal.status] ?? j.lastSignal.status
                    : SIGNAL_LABEL[j.lastSignal.type] ?? j.lastSignal.type}{" "}
                  · {agoLabel(j.lastSignal.ts, nowEpoch)}
                </span>
              ) : (
                <span className="muted">No updates from {j.name} yet</span>
              )}
              {j.lastFix ? (
                <span title={`${j.lastFix.lat.toFixed(4)}, ${j.lastFix.lon.toFixed(4)}`}>
                  📍 GPS · {agoLabel(j.lastFix.ts, nowEpoch)}
                </span>
              ) : (
                <span className="muted">📍 no GPS: timetable estimate</span>
              )}
              {isStale ? <span className="stale-warn">⚠ quiet for {staleness} min</span> : null}
            </div>

            {renderFogAhead(j.fogAhead)}
          </article>
        );
      })}
    </section>
  );
}
