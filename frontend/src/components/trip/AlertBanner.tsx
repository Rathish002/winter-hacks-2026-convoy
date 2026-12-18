import { useState } from "react";
import hubsData from "@contracts/hubs.json";
import type { Alternative, LiveView, Relaxation, Segment, SegmentMode } from "@contracts/types";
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

function formatSegmentChain(segments: Segment[]): string {
  if (segments.length === 0) {
    return "";
  }
  const parts = segments.map((seg) => {
    const icon = MODE_ICON[seg.mode];
    if (seg.mode === "train" && seg.to !== "GOA") {
      return `${icon} to ${hubShortName(seg.to)} ${fmt24(seg.arrive)}`;
    }
    return `${icon} ${fmt24(seg.depart)}–${fmt24(seg.arrive)}`;
  });
  const last = segments[segments.length - 1];
  if (last && last.to === "GOA") {
    parts.push("Goa");
  }
  return parts.join(" → ");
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

function renderAlternativeCard(
  alt: Alternative,
  index: 0 | 1,
  canDecide: boolean,
  answering: boolean,
  onChoose: (idx: 0 | 1) => void
) {
  const chain = formatSegmentChain(alt.segments);
  const arriveEpoch = alt.kind === "shiftMeetup" && alt.newTargetEpoch ? alt.newTargetEpoch : alt.arriveEpoch;
  const arrivalLabel =
    alt.kind === "shiftMeetup"
      ? `New meetup: ${formatIstDateTime(arriveEpoch)} IST`
      : `Arrives: ${formatIstDateTime(arriveEpoch)} IST`;

  return (
    <div key={`${alt.kind}-${index}`} className="alt-card">
      <div className="row-between">
        <strong>Option {index + 1}</strong>
        {alt.needsConcession ? (
          <span className="pill pill-amber">{CONCESSION_BADGE[alt.needsConcession]}</span>
        ) : null}
      </div>

      <div style={{ fontSize: "0.9rem" }}>{alt.summary}</div>

      {chain ? <div className="alt-chain">{chain}</div> : null}

      <div className="row-between" style={{ fontSize: "0.85rem" }}>
        <span>{arrivalLabel}</span>
        <span>
          <strong>{alt.extraCost > 0 ? `+${formatInr(alt.extraCost)}` : "₹0 extra"}</strong> ·{" "}
          {Math.round(alt.pOnTime * 100)}% on time
        </span>
      </div>

      {canDecide ? (
        <Button variant="primary" disabled={answering} onClick={() => onChoose(index)}>
          {answering ? "Sending..." : `Choose option ${index + 1}`}
        </Button>
      ) : null}
    </div>
  );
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
          {bodyText ? <p style={{ margin: 0 }}>{bodyText}</p> : null}

          {hasAlternatives ? (
            <div className="alt-grid">
              {alternatives.slice(0, 2).map((alt, i) =>
                renderAlternativeCard(alt, (i === 1 ? 1 : 0), canDecide, answering, (idx) =>
                  onRespond(pendingProposal.proposalId, true, idx)
                )
              )}
            </div>
          ) : (
            <>
              {pendingProposal.type === "planB" && pendingProposal.option ? (
                <div className="info-banner" style={{ padding: "8px 12px", background: "#FFFFFF" }}>
                  <strong>Proposed Plan B:</strong>{" "}
                  {MODE_ICON[pendingProposal.option.mode]} {pendingProposal.option.mode} ·{" "}
                  {formatIstDateTime(pendingProposal.option.depart)} →{" "}
                  {formatIstDateTime(pendingProposal.option.arrive)} IST ·{" "}
                  {formatInr(pendingProposal.option.price)}
                </div>
              ) : null}

              {pendingProposal.type === "shiftMeetup" && pendingProposal.newTargetEpoch ? (
                <div className="info-banner" style={{ padding: "8px 12px", background: "#FFFFFF" }}>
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
