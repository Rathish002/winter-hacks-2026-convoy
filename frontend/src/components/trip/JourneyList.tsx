import hubsData from "@contracts/hubs.json";
import type { FogPoint, FogSource, LiveJourney, Mode } from "@contracts/types";
import { formatIstDateTime, formatIstTime, formatSignedDelay } from "../../utils/format";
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

const SOURCE_LABEL: Record<FogSource, string> = {
  metar: "live obs",
  forecast: "forecast",
  baseline: "baseline",
  demo: "demo",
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

function hubDisplayName(code: string): string {
  for (const route of Object.values(hubsData.routes)) {
    const found = route.find((h) => h.code === code);
    if (found) {
      return found.name.replace(/\s+Jn$/i, "");
    }
  }
  return code;
}

function renderFogAhead(fogAhead: FogPoint[] | undefined) {
  if (!fogAhead || fogAhead.length === 0) {
    return null;
  }
  return (
    <div className="stack-sm">
      <span className="muted" style={{ fontSize: "0.78rem", fontWeight: 600 }}>
        Fog ahead
      </span>
      <div className="fog-strip">
        {fogAhead.map((fp) => {
          const chip = fogChip(fp.fog);
          return (
            <span key={`${fp.hub}-${fp.at}`} className="fog-node">
              <span>
                <strong>{hubDisplayName(fp.hub)}</strong> {formatIstTime(fp.at)}
              </span>
              <span className={chip.className}>{chip.label}</span>
              <span className="fog-source">{SOURCE_LABEL[fp.source]}</span>
            </span>
          );
        })}
      </div>
    </div>
  );
}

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
            j.etaEpoch !== null && (j.forecast || j.estimate)
              ? `ETA ${formatIstTime(j.etaEpoch)} ± ${j.forecast?.sdMin ?? j.estimate?.sdMin ?? 0} min`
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

              {j.forecast && j.estimate ? (
                <div style={{ fontSize: "0.86rem" }}>
                  Now: <strong>{formatSignedDelay(j.estimate.delayMin)}</strong> · Forecast at Goa:{" "}
                  <strong>
                    {formatSignedDelay(j.forecast.delayMin)} ± {j.forecast.sdMin} m
                  </strong>
                </div>
              ) : null}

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

              {renderFogAhead(j.fogAhead)}
            </article>
          );
        })}
      </div>
    </section>
  );
}
