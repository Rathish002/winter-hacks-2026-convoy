import { useCallback, useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import type { LiveView } from "@contracts/types";
import { ApiError, getLive, respondProposal } from "../api/client";
import { ErrorBanner } from "../components/ErrorBanner";
import { Spinner } from "../components/Spinner";
import { StatusPill } from "../components/StatusPill";
import { Toast } from "../components/Toast";
import { AlertBanner } from "../components/trip/AlertBanner";
import { DemoPanel } from "../components/trip/DemoPanel";
import { JourneyList, riskTone } from "../components/trip/JourneyList";
import { MomentsPanel } from "../components/trip/MomentsPanel";
import { MyJourney } from "../components/trip/MyJourney";
import { TripMap } from "../components/trip/TripMap";
import { travelDayOpensAt, WaitingRoom } from "../components/trip/WaitingRoom";
import { captureTokenFromUrl, getSession, updateSession } from "../session";
import { formatIstDateTime, formatIstTime, formatSignedDelay } from "../utils/format";

function formatUpdatedAgo(updatedAtEpoch: number, nowEpoch: number): string {
  const diffMin = Math.max(0, Math.round((nowEpoch - updatedAtEpoch) / 60));
  if (diffMin < 1) {
    return "Updated just now";
  }
  return `Updated ${diffMin} min ago`;
}

function formatCountdown(seconds: number): string {
  if (seconds <= 0) {
    return "now";
  }
  const min = Math.floor(seconds / 60);
  const days = Math.floor(min / 1440);
  const hours = Math.floor((min % 1440) / 60);
  if (days > 0) {
    return `${days}d ${hours}h`;
  }
  return hours > 0 ? `${hours}h ${min % 60}m` : `${min % 60}m`;
}

export function Trip() {
  const { groupId = "" } = useParams();
  const [searchParams, setSearchParams] = useSearchParams();

  const [live, setLive] = useState<LiveView | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [respondError, setRespondError] = useState<string | null>(null);
  const [answering, setAnswering] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const [nowEpoch, setNowEpoch] = useState(() => Math.floor(Date.now() / 1000));

  const session = groupId ? getSession(groupId) : null;
  const isDemo = searchParams.get("demo") === "1";
  const momentsOpen = searchParams.get("panel") === "moments";   // toggled by the "Moments" button in the top bar
  const [viewerOverride, setViewerOverride] = useState<string | undefined>(() => {
    const asParam = searchParams.get("as");
    if (asParam !== null) {
      return asParam || undefined;
    }
    return isDemo ? undefined : session?.memberId;
  });

  const currentMemberId = viewerOverride ?? (isDemo ? undefined : session?.memberId);

  const fetchLive = useCallback(async () => {
    if (!groupId) {
      return;
    }
    try {
      const data = await getLive(groupId);
      setLive(data);
      setNowEpoch(Math.floor(Date.now() / 1000));
      setError(null);
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.status === 403 ? "Missing or invalid invite link." : err.error);
      } else {
        setError("Could not load live trip status.");
      }
    } finally {
      setLoading(false);
    }
  }, [groupId]);

  useEffect(() => {
    if (!groupId) {
      return;
    }
    captureTokenFromUrl(groupId);

    const confirmed = searchParams.get("confirmed");
    if (confirmed === "yes" || confirmed === "no") {
      setToast("Thanks — your answer was recorded");
      const next = new URLSearchParams(searchParams);
      next.delete("confirmed");
      setSearchParams(next, { replace: true });
    }
  }, [groupId, searchParams, setSearchParams]);

  useEffect(() => {
    if (!groupId) {
      return undefined;
    }
    void fetchLive();

    const pollTimer = window.setInterval(() => {
      void fetchLive();
    }, 15000);

    const clockTimer = window.setInterval(() => {
      setNowEpoch(Math.floor(Date.now() / 1000));
    }, 30000);

    const onFocus = () => {
      void fetchLive();
    };
    window.addEventListener("focus", onFocus);

    return () => {
      window.clearInterval(pollTimer);
      window.clearInterval(clockTimer);
      window.removeEventListener("focus", onFocus);
    };
  }, [groupId, fetchLive]);

  async function handleRespond(proposalId: string, accept: boolean, alternativeIndex?: 0 | 1) {
    if (!groupId || !live) {
      return;
    }
    setRespondError(null);
    setAnswering(true);
    const memberId =
      currentMemberId ?? live.pendingProposal?.member ?? live.journeys[0]?.memberId ?? "member";

    try {
      await respondProposal(groupId, proposalId, {
        memberId,
        accept,
        ...(accept && alternativeIndex !== undefined ? { alternativeIndex } : {}),
      });
      setToast(accept ? "Change accepted — updating plan." : "Kept current plan.");
      await fetchLive();
    } catch (err) {
      if (err instanceof ApiError && err.status === 410) {
        setRespondError("This decision was already made");
        await fetchLive();
      } else if (err instanceof ApiError) {
        setRespondError(err.error);
      } else {
        setRespondError("Could not send your response.");
      }
    } finally {
      setAnswering(false);
    }
  }

  if (loading && !live) {
    return (
      <div className="card">
        <Spinner label="Loading live trip..." />
      </div>
    );
  }

  if (!live) {
    return (
      <div className="card stack-md">
        <ErrorBanner message={error ?? "Live trip data unavailable."} />
        <Link to={`/g/${groupId}`} className="btn btn-secondary">
          Back to group
        </Link>
      </div>
    );
  }

  function handleSelectViewer(memberId: string) {
    const nextId = memberId || undefined;
    setViewerOverride(nextId);
    if (groupId && nextId) {
      updateSession(groupId, { memberId: nextId });
    }
  }

  // Before travel day the room is a waiting room; the live map opens at 00:00 IST on the first departure day
  // (the monitor emails everyone then). ?demo=1 always shows the map.
  const opensAt = travelDayOpensAt(live.journeys);
  if (!isDemo && opensAt !== null && nowEpoch < opensAt) {
    return (
      <>
        <WaitingRoom
          groupId={groupId}
          live={live}
          nowEpoch={nowEpoch}
          opensAt={opensAt}
          currentMemberId={currentMemberId}
          onUpdated={fetchLive}
          onNotify={(msg) => setToast(msg)}
        />
        <Toast message={toast} onDismiss={() => setToast(null)} />
      </>
    );
  }

  const latestEta = live.journeys.reduce<number | null>((m, j) => {
    const end = j.status === "CANCELLED" ? null : j.etaEpoch ?? j.scheduledArrive;
    return end === null ? m : Math.max(m ?? end, end);
  }, null);
  const atRisk = live.journeys.filter((j) => riskTone(j).tone !== "green").length;
  const arrived = live.journeys.filter((j) => j.status === "ARRIVED").length;

  return (
    <div className="trip-dash">
      <AlertBanner
        live={live}
        currentMemberId={currentMemberId}
        isOrganiser={!isDemo && Boolean(session?.isOrganiser)}
        answering={answering}
        respondError={respondError}
        onRespond={(pid, accept, idx) => void handleRespond(pid, accept, idx)}
      />

      <ErrorBanner message={error} />

      <div className="trip-dash-grid">
        <div className="trip-dash-map">
          <TripMap journeys={live.journeys} nowEpoch={nowEpoch} />
        </div>

        <aside className="trip-dash-side">
          {momentsOpen ? (
            <MomentsPanel
              groupId={groupId}
              journeys={live.journeys}
              currentMemberId={currentMemberId}
              nowEpoch={nowEpoch}
              onNotify={(msg) => setToast(msg)}
            />
          ) : (
            <>
            <header className="trip-hero">
              <div className="row-between">
                <div>
                  <span className="dock-kicker">Live trip monitor</span>
                  <h1 className="trip-hero-title">
                    Meetup in <span className="countdown">{formatCountdown(live.meetupTargetEpoch - nowEpoch)}</span>
                  </h1>
                  <span className="muted">{formatIstDateTime(live.meetupTargetEpoch)} IST · Goa</span>
                </div>
                <div className="trip-hero-status">
                  <StatusPill status={live.status} />
                  <span className="muted">{formatUpdatedAgo(live.updatedAt, nowEpoch)}</span>
                </div>
              </div>
              <div className="hero-stats">
                <span className={`hero-stat ${atRisk ? "tone-amber" : "tone-green"}`}>
                  {atRisk
                    ? `⚠ ${atRisk} traveller${atRisk === 1 ? "" : "s"} need${atRisk === 1 ? "s" : ""} attention`
                    : "✓ Everyone on track"}
                </span>
                <span className="hero-stat">
                  🏁 {arrived}/{live.journeys.length} arrived
                </span>
                {latestEta !== null ? (
                  <span className="hero-stat">
                    Last arrival {formatIstTime(latestEta)}
                    {latestEta > live.meetupTargetEpoch
                      ? ` (${formatSignedDelay((latestEta - live.meetupTargetEpoch) / 60)} vs meetup)`
                      : ""}
                  </span>
                ) : null}
              </div>
              <Link to={`/g/${groupId}/plans`} className="hero-link">
                ← View locked plan
              </Link>
            </header>

            <JourneyList journeys={live.journeys} nowEpoch={nowEpoch} currentMemberId={currentMemberId} />

            <MyJourney
              groupId={groupId}
              journeys={live.journeys}
              sessionMemberId={currentMemberId}
              nowEpoch={nowEpoch}
              onUpdated={fetchLive}
              onNotify={(msg) => setToast(msg)}
            />
            </>
          )}
        </aside>
      </div>

      {isDemo ? (
        <DemoPanel
          groupId={groupId}
          journeys={live.journeys}
          viewerMemberId={currentMemberId}
          onSelectViewer={handleSelectViewer}
          onUpdated={fetchLive}
          onNotify={(msg) => setToast(msg)}
        />
      ) : null}

      <Toast message={toast} onDismiss={() => setToast(null)} />
    </div>
  );
}
