import type { LiveView, Mode } from "@contracts/types";
import { formatInr, formatIstDateTime } from "../../utils/format";
import { Button } from "../Button";
import { ErrorBanner } from "../ErrorBanner";

interface AlertBannerProps {
  live: LiveView;
  answering: boolean;
  respondError: string | null;
  onRespond: (proposalId: string, accept: boolean) => void;
}

const MODE_ICON: Record<Mode, string> = {
  flight: "✈",
  train: "🚆",
  bus: "🚌",
};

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

export function AlertBanner({ live, answering, respondError, onRespond }: AlertBannerProps) {
  const { alert, pendingProposal } = live;

  if (alert.level === "WATCH" && !pendingProposal) {
    return null;
  }

  const isAct = alert.level === "ACT" || Boolean(pendingProposal);
  const toneClass = isAct ? "alert-act" : "alert-heads-up";
  const affectedName = findAffectedName(live);

  return (
    <section
      className={`sticky-alert ${toneClass} stack-sm`}
      role="region"
      aria-label="Trip alert"
      aria-live="polite"
    >
      <div className="row-between">
        <strong>
          {isAct ? `Action needed — ${affectedName}` : `${affectedName} may be late`}
        </strong>
        <span className={`pill ${isAct ? "pill-red" : "pill-amber"}`}>{alert.level}</span>
      </div>

      {!pendingProposal && !isAct ? (
        <p style={{ margin: 0 }}>
          We&apos;re keeping a close watch on {affectedName}&apos;s arrival window. No change is needed yet.
        </p>
      ) : null}

      {pendingProposal ? (
        <div className="stack-sm">
          {pendingProposal.message ? (
            <>
              <div style={{ fontWeight: 600 }}>{pendingProposal.message.subject}</div>
              <p style={{ margin: 0 }}>{pendingProposal.message.text}</p>
            </>
          ) : null}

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

          <ErrorBanner message={respondError} />

          <div className="row-wrap">
            <Button
              variant="primary"
              disabled={answering}
              onClick={() => onRespond(pendingProposal.proposalId, true)}
            >
              {answering ? "Sending..." : "Accept"}
            </Button>
            <Button
              variant="danger"
              disabled={answering}
              onClick={() => onRespond(pendingProposal.proposalId, false)}
            >
              Reject
            </Button>
          </div>
        </div>
      ) : null}
    </section>
  );
}
