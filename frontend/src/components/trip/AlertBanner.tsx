import { useState } from "react";
import hubsData from "@contracts/hubs.json";
import type { Alternative, LiveView, Relaxation, SegmentMode } from "@contracts/types";
import { formatInr, formatIstDateTime } from "../../utils/format";
import { Button } from "../Button";
import { ErrorBanner } from "../ErrorBanner";

interface AlertBannerProps {
  live: LiveView;
  currentMemberId?: string;
  isOrganiser?: boolean;
  answering: boolean;
  respondError: string | null;
  onRespond: (proposalId: string, accept: boolean, alternativeIndex?: 0 | 1) => void;
}

const MODE_ICON: Record<SegmentMode, string> = {
  flight: "✈",
  train: "🚆",
  bus: "🚌",
  taxi: "🚕",
};

const CONCESSION_BADGE: Record<Relaxation, string> = {
  "modes+flight": "needs OK to fly",
  "modes+bus": "needs OK for bus",
  "modes+train": "needs OK for train",
  noOvernight: "needs OK for overnight",
  "budget+15%": "needs +15% budget",
};

const ist24Formatter = new Intl.DateTimeFormat("en-IN", {
  timeZone: "Asia/Kolkata",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

function fmt24(epochSec: number): string {
  return ist24Formatter.format(new Date(epochSec * 1000));
}

function hubShortName(code: string): string {
  for (const route of Object.values(hubsData.routes)) {
    const found = route.find((h) => h.code === code);
    if (found) {
      return found.name.replace(/\s+Jn$/i, "");
    }
  }
  return code === "GOA" ? "Goa" : code;
}

function findAffectedName(live: LiveView): string {
  if (live.pendingProposal) {
    const m = live.journeys.find((j) => j.memberId === live.pendingProposal?.member);
    if (m) {
      return m.name;
    }
  }
  const sorted = [...live.journeys].sort((a, b) => (b.pMiss ?? 0) - (a.pMiss ?? 0));
  return sorted[0]?.name ?? "A traveller";
}

function optionTitle(alt: Alternative): string {
  const last = alt.segments[alt.segments.length - 1];
  switch (alt.kind) {
    case "reroute": {
      const mode = alt.segments.find((seg) => seg.mode !== "taxi" && seg.from !== alt.segments[0]?.from)?.mode;
      return `Switch${mode ? ` to a ${mode}` : ""} at ${hubShortName(alt.via ?? last?.from ?? "")}`;
    }
    case "planB":
      return `Take a different ${last?.mode ?? "journey"}`;
    case "shiftMeetup":
      return "Stay on, move the meetup";
    default:
      return "Stay on your current journey";
  }
}

/** The steps of an option as icon + label chips; a meetup shift has no segments, so it gets two synthetic steps. */
function optionSteps(alt: Alternative, travelMode: string): Array<{ icon: string; text: string }> {
  if (alt.segments.length === 0) {
    return [
      { icon: MODE_ICON[travelMode as SegmentMode] ?? "🚆", text: `Stay on your ${travelMode}` },
      { icon: "🤝", text: `Group meets ${alt.newTargetEpoch ? fmt24(alt.newTargetEpoch) : "later"}` },
    ];
  }
  const steps = alt.segments.map((seg) => ({
    icon: MODE_ICON[seg.mode],
    text:
      seg.mode === "train" && seg.to !== "GOA"
        ? `to ${hubShortName(seg.to)} · ${fmt24(seg.arrive)}`
        : `${hubShortName(seg.from)} ${fmt24(seg.depart)} → ${hubShortName(seg.to)} ${fmt24(seg.arrive)}`,
  }));
  const last = alt.segments[alt.segments.length - 1];
  if (last && last.to !== "GOA") {
    steps.push({ icon: "🚕", text: "taxi to Goa" });
  }
  return steps;
}

function onTimeTone(p: number): string {
  if (p >= 0.8) {
    return "green";
  }
  return p >= 0.5 ? "amber" : "red";
}

function renderOptionRow(
  alt: Alternative,
  index: 0 | 1,
  travelMode: string,
  recommended: boolean,
  canDecide: boolean,
  answering: boolean,
  onChoose: (idx: 0 | 1) => void
) {
  const isShift = alt.kind === "shiftMeetup" && alt.newTargetEpoch !== null;
  const arriveEpoch = isShift && alt.newTargetEpoch ? alt.newTargetEpoch : alt.arriveEpoch;
  const pct = Math.round(alt.pOnTime * 100);

  return (
    <li key={`${alt.kind}-${index}`} className={`option-row${recommended ? " is-recommended" : ""}`}>
      <span className="option-num" aria-hidden>
        {index + 1}
      </span>

      <div className="option-main">
        <div className="option-title">
          <strong>{optionTitle(alt)}</strong>
          {recommended ? <span className="option-tag tag-best">★ Recommended</span> : null}
          {alt.needsConcession ? (
            <span className="option-tag tag-ask">{CONCESSION_BADGE[alt.needsConcession]}</span>
          ) : null}
        </div>
        <ol className="option-steps">
          {optionSteps(alt, travelMode).map((step, i) => (
            <li key={i}>
              <span aria-hidden>{step.icon}</span> {step.text}
            </li>
          ))}
        </ol>
      </div>

      <dl className="option-facts">
        <div>
          <dt>{isShift ? "New meetup" : "Reach Goa"}</dt>
          <dd>{formatIstDateTime(arriveEpoch)}</dd>
        </div>
        <div>
          <dt>Extra cost</dt>
          <dd>{alt.extraCost > 0 ? `+${formatInr(alt.extraCost)}` : "None"}</dd>
        </div>
        <div>
          <dt>On time</dt>
          <dd>
            <span className={`ontime-bar tone-${onTimeTone(alt.pOnTime)}`}>
              <span style={{ width: `${pct}%` }} />
            </span>
            {pct}%
          </dd>
        </div>
      </dl>

      {canDecide ? (
        <Button
          variant={recommended ? "primary" : "secondary"}
          className="option-choose"
          disabled={answering}
          onClick={() => onChoose(index)}
        >
          {answering ? "Sending..." : "Choose"}
        </Button>
      ) : null}
    </li>
  );
}

/** First sentence of the alert text: the "how late" headline. The options themselves are shown as rows below. */
function leadSentence(text: string | undefined): string | undefined {
  if (!text) {
    return undefined;
  }
  const match = text.match(/^.*?[.!?](\s|$)/);
  return (match ? match[0] : text).trim();
}

export function AlertBanner({
  live,
  currentMemberId,
  isOrganiser = false,
  answering,
  respondError,
  onRespond,
}: AlertBannerProps) {
  const { alert, pendingProposal } = live;
  const [collapsed, setCollapsed] = useState(false);

  if (alert.level === "WATCH" && !pendingProposal) {
    return null;
  }

  const isAct = alert.level === "ACT" || Boolean(pendingProposal);
  const toneClass = isAct ? "alert-act" : "alert-heads-up";
  const affectedName = findAffectedName(live);

  const isAffectedTraveller = Boolean(
    pendingProposal && currentMemberId && currentMemberId === pendingProposal.member
  );
  const canDecide = isAffectedTraveller || isOrganiser;
  const alternatives = pendingProposal?.alternatives ?? null;
  const hasAlternatives = Array.isArray(alternatives) && alternatives.length > 0;
  const shown = (alternatives ?? []).slice(0, 2);   // respond accepts alternativeIndex 0 | 1
  // Lower score = better (engine sorts alternatives ascending by score).
  const bestIndex = shown.reduce((best, alt, i) => (alt.score < shown[best].score ? i : best), 0);
  const travelMode =
    live.journeys.find((j) => j.memberId === pendingProposal?.member)?.mode ?? "train";

  const heading = isAffectedTraveller
    ? pendingProposal?.message?.travellerSubject ?? "Your train is running late"
    : isAct
      ? `Action needed — ${affectedName}`
      : `${affectedName} may be late`;

  const bodySubject = !isAffectedTraveller ? pendingProposal?.message?.subject : undefined;
  const bodyText = isAffectedTraveller
    ? pendingProposal?.message?.travellerText ?? pendingProposal?.message?.text
    : pendingProposal?.message?.text;

  return (
    <section
      className={`sticky-alert ${toneClass} stack-sm`}
      role="region"
      aria-label="Trip alert"
      aria-live="polite"
    >
      <div className="row-between">
        <strong>{heading}</strong>
        <div className="row-wrap">
          <span className={`pill ${isAct ? "pill-red" : "pill-amber"}`}>{alert.level}</span>
          <button
            type="button"
            className="btn btn-ghost"
            style={{ minHeight: "32px", padding: "0 10px", fontSize: "0.8rem" }}
            onClick={() => setCollapsed((c) => !c)}
          >
            {collapsed ? "Show details" : "Minimize"}
          </button>
        </div>
      </div>

      {!collapsed && !pendingProposal && !isAct ? (
        <p style={{ margin: 0 }}>
          We&apos;re keeping a close watch on {affectedName}&apos;s arrival window. No change is needed yet.
        </p>
      ) : null}

      {!collapsed && pendingProposal ? (
        <div className="stack-sm">
          {bodySubject ? <div style={{ fontWeight: 600 }}>{bodySubject}</div> : null}
          {bodyText ? (
            <p style={{ margin: 0 }}>{hasAlternatives ? leadSentence(bodyText) : bodyText}</p>
          ) : null}

          {hasAlternatives ? (
            <>
              <div className="option-prompt">
                {canDecide
                  ? "Pick one option, or keep your current plan:"
                  : `Waiting for ${affectedName} to choose:`}
              </div>
              <ol className="option-list">
                {shown.map((alt, i) =>
                  renderOptionRow(
                    alt,
                    i === 1 ? 1 : 0,
                    travelMode,
                    i === bestIndex,
                    canDecide,
                    answering,
                    (idx) => onRespond(pendingProposal.proposalId, true, idx)
                  )
                )}
              </ol>
            </>
          ) : (
            <>
              {pendingProposal.type === "planB" && pendingProposal.option ? (
                <div className="info-banner" style={{ padding: "8px 12px" }}>
                  <strong>Proposed Plan B:</strong>{" "}
                  {MODE_ICON[pendingProposal.option.mode]} {pendingProposal.option.mode} ·{" "}
                  {formatIstDateTime(pendingProposal.option.depart)} →{" "}
                  {formatIstDateTime(pendingProposal.option.arrive)} IST ·{" "}
                  {formatInr(pendingProposal.option.price)}
                </div>
              ) : null}

              {pendingProposal.type === "shiftMeetup" && pendingProposal.newTargetEpoch ? (
                <div className="info-banner" style={{ padding: "8px 12px" }}>
                  <strong>Proposed meetup shift:</strong>{" "}
                  {formatIstDateTime(pendingProposal.newTargetEpoch)} IST
                </div>
              ) : null}
            </>
          )}

          <ErrorBanner message={respondError} />

          {canDecide ? (
            <div className="row-wrap">
              {!hasAlternatives ? (
                <Button
                  variant="primary"
                  disabled={answering}
                  onClick={() => onRespond(pendingProposal.proposalId, true)}
                >
                  {answering ? "Sending..." : "Accept"}
                </Button>
              ) : null}
              <Button
                variant={hasAlternatives ? "secondary" : "danger"}
                disabled={answering}
                onClick={() => onRespond(pendingProposal.proposalId, false)}
              >
                {hasAlternatives ? "Keep current plan" : "Reject"}
              </Button>
            </div>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
