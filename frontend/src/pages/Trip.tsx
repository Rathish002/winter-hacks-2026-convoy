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
import { JourneyList } from "../components/trip/JourneyList";
import { MyJourney } from "../components/trip/MyJourney";
import { TripMap } from "../components/trip/TripMap";
import { captureTokenFromUrl, getSession, updateSession } from "../session";

function formatUpdatedAgo(updatedAtEpoch: number, nowEpoch: number): string {
  const diffMin = Math.max(0, Math.round((nowEpoch - updatedAtEpoch) / 60));
  if (diffMin < 1) {
    return "Updated just now";
  }
  return `Updated ${diffMin} min ago`;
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

  return (
    <div className="stack-md">
      <AlertBanner
        live={live}
        currentMemberId={currentMemberId}
        isOrganiser={!isDemo && Boolean(session?.isOrganiser)}
        answering={answering}
        respondError={respondError}
        onRespond={(pid, accept, idx) => void handleRespond(pid, accept, idx)}
      />

      <div className="row-between">
        <div>
          <h1>Live trip monitor</h1>
          <Link to={`/g/${groupId}/plans`} className="muted">
            ← View locked plan
          </Link>
        </div>
        <div className="row-wrap">
          <span className="muted" style={{ fontSize: "0.85rem" }}>
            {formatUpdatedAgo(live.updatedAt, nowEpoch)}
          </span>
          <StatusPill status={live.status} />
        </div>
      </div>

      <ErrorBanner message={error} />

      <TripMap journeys={live.journeys} nowEpoch={nowEpoch} />

      <JourneyList meetupTargetEpoch={live.meetupTargetEpoch} journeys={live.journeys} />

      <MyJourney
        groupId={groupId}
        journeys={live.journeys}
        sessionMemberId={currentMemberId}
        nowEpoch={nowEpoch}
        onUpdated={fetchLive}
        onNotify={(msg) => setToast(msg)}
      />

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
