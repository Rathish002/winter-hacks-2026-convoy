import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import citiesData from "@contracts/cities.json";
import type { GetGroupResponse, GroupStatus } from "@contracts/types";
import { ApiError, getGroup, startPlanning } from "../api/client";
import { Button } from "../components/Button";
import { ErrorBanner } from "../components/ErrorBanner";
import { Spinner } from "../components/Spinner";
import { StatusPill } from "../components/StatusPill";
import { Toast } from "../components/Toast";
import { captureTokenFromUrl, getSession } from "../session";
import { formatIstDateTime, formatIstRange } from "../utils/format";

const PLANNING_OR_LATER: ReadonlySet<GroupStatus> = new Set([
  "PLANNING",
  "PLANS_READY",
  "STALE_PLANS",
  "PLANNING_FAILED",
  "LOCKED",
  "TRAVELLING",
  "ARRIVED",
]);

export function GroupHome() {
  const { groupId = "" } = useParams();
  const navigate = useNavigate();

  const [data, setData] = useState<GetGroupResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [waitingNames, setWaitingNames] = useState<string[]>([]);
  const [starting, setStarting] = useState(false);
  const [toast, setToast] = useState<string | null>(null);

  const session = groupId ? getSession(groupId) : null;

  const fetchGroup = useCallback(async () => {
    if (!groupId) {
      return;
    }
    try {
      const res = await getGroup(groupId);
      setData(res);
      setError(null);
      if (PLANNING_OR_LATER.has(res.group.status)) {
        navigate(`/g/${groupId}/plans`, { replace: true });
      }
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.status === 403 ? "Missing or invalid invite link. Ask the organiser for the full invite URL." : err.error);
      } else {
        setError("Could not load the group.");
      }
    } finally {
      setLoading(false);
    }
  }, [groupId, navigate]);

  useEffect(() => {
    if (!groupId) {
      return undefined;
    }
    captureTokenFromUrl(groupId);
    void fetchGroup();
    const interval = window.setInterval(() => {
      void fetchGroup();
    }, 5000);
    return () => window.clearInterval(interval);
  }, [groupId, fetchGroup]);

  async function handleStartPlanning() {
    if (!groupId) {
      return;
    }
    setError(null);
    setWaitingNames([]);
    setStarting(true);
    try {
      await startPlanning(groupId);
      navigate(`/g/${groupId}/plans`);
    } catch (err) {
      if (err instanceof ApiError) {
        const details = err.details as { waitingFor?: string[] } | undefined;
        const waitingIds = Array.isArray(details?.waitingFor) ? details.waitingFor : [];
        if (waitingIds.length > 0 && data) {
          const nameById = new Map(data.members.map((m) => [m.memberId, m.name]));
          setWaitingNames(waitingIds.map((id) => nameById.get(id) ?? id));
        }
        setError(err.error);
      } else {
        setError("Could not start planning.");
      }
    } finally {
      setStarting(false);
    }
  }

  async function copyInviteLink() {
    if (!groupId) {
      return;
    }
    const token = getSession(groupId)?.token;
    const url = token ? `${window.location.origin}/g/${groupId}?t=${token}` : window.location.href;
    try {
      await navigator.clipboard.writeText(url);
      setToast("Invite link copied.");
    } catch {
      setToast("Could not access clipboard.");
    }
  }

  if (loading && !data) {
    return (
      <div className="card">
        <Spinner label="Loading group..." />
      </div>
    );
  }

  if (!data) {
    return (
      <div className="card stack-md">
        <ErrorBanner message={error ?? "Group not found."} />
        <Link to="/" className="btn btn-secondary">
          Back home
        </Link>
      </div>
    );
  }

  const { group, members } = data;
  const submittedCount = members.filter((m) => m.status === "SUBMITTED").length;

  return (
    <div className="stack-md">
      <section className="card stack-md">
        <div className="row-between">
          <div>
            <h1>{group.name}</h1>
            <p className="muted" style={{ margin: "4px 0 0" }}>
              Destination: {group.destination}
              {group.event ? ` · ${group.event}` : ""} · Organised by {group.organiserName}
            </p>
          </div>
          <StatusPill status={group.status} />
        </div>

        <div className="info-banner stack-sm">
          <div>
            <strong>Arrival window:</strong> {formatIstRange(group.arriveFromEpoch, group.arriveToEpoch)}
          </div>
          <div>
            <strong>Meetup target:</strong> {formatIstDateTime(group.meetupTargetEpoch)} IST
          </div>
          <div>
            <strong>Progress:</strong> {submittedCount} of {members.length} friends ready
            {group.quorum > 0 ? ` (quorum ${group.quorum})` : ""}
          </div>
        </div>

        <ErrorBanner
          message={error}
          details={waitingNames.length > 0 ? waitingNames.map((n) => `Waiting for ${n}`) : undefined}
        />

        <div className="row-wrap">
          <Link to={`/g/${groupId}/join`} className="btn btn-primary">
            {session?.memberId ? "Update my preferences" : "Add my preferences"}
          </Link>

          {session?.isOrganiser ? (
            <Button variant="secondary" onClick={handleStartPlanning} disabled={starting}>
              {starting ? "Starting..." : "Start planning"}
            </Button>
          ) : null}

          <Button variant="ghost" onClick={copyInviteLink}>
            Copy invite link
          </Button>
        </div>
      </section>

      <section className="card stack-md">
        <h2>Friends ({members.length})</h2>
        {members.length === 0 ? (
          <p className="muted" style={{ margin: 0 }}>
            No one has submitted preferences yet. Be the first!
          </p>
        ) : (
          <ul className="member-list">
            {members.map((m) => {
              const cityName = citiesData[m.origin]?.name ?? m.origin;
              return (
                <li key={m.memberId} className="member-item">
                  <div>
                    <strong>{m.name}</strong>{" "}
                    <span className="muted">
                      ({cityName} · {m.origin})
                    </span>
                  </div>
                  <StatusPill status={m.status} />
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <Toast message={toast} onDismiss={() => setToast(null)} />
    </div>
  );
}
