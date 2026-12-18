import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import type {
  GetPlansResponse,
  GroupStatus,
  MemberSummary,
  PlanLabel,
  VoteChoice,
  VoteResponse,
} from "@contracts/types";
import { ApiError, getGroup, getPlans, startPlanning, vote } from "../api/client";
import { Button } from "../components/Button";
import { ErrorBanner } from "../components/ErrorBanner";
import { Spinner } from "../components/Spinner";
import { StatusPill } from "../components/StatusPill";
import { ExplanationCard } from "../components/plans/ExplanationCard";
import { OfferList } from "../components/plans/OfferList";
import { PlanCard } from "../components/plans/PlanCard";
import { PlanDetail } from "../components/plans/PlanDetail";
import { PlanningChecklist } from "../components/plans/PlanningChecklist";
import { VotingPanel } from "../components/plans/VotingPanel";
import { captureTokenFromUrl, getSession } from "../session";

const TRIP_STATUSES: ReadonlySet<GroupStatus> = new Set(["LOCKED", "TRAVELLING", "ARRIVED"]);

export function Plans() {
  const { groupId = "" } = useParams();
  const navigate = useNavigate();

  const [groupName, setGroupName] = useState("Trip plans");
  const [members, setMembers] = useState<MemberSummary[]>([]);
  const [plansData, setPlansData] = useState<GetPlansResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [selectedLabel, setSelectedLabel] = useState<PlanLabel>("safest");
  const [voterId, setVoterId] = useState("");
  const [tally, setTally] = useState<VoteResponse | null>(null);
  const [submittingVote, setSubmittingVote] = useState(false);
  const [replanning, setReplanning] = useState(false);
  const [lockedBanner, setLockedBanner] = useState(false);

  const lockedRef = useRef(false);
  const session = groupId ? getSession(groupId) : null;

  const memberNames = useMemo(
    () => new Map(members.map((m) => [m.memberId, m.name])),
    [members]
  );

  const loadData = useCallback(async () => {
    if (!groupId) {
      return;
    }
    try {
      const [groupRes, plansRes] = await Promise.all([getGroup(groupId), getPlans(groupId)]);
      setGroupName(groupRes.group.name);
      setMembers(groupRes.members);
      setPlansData(plansRes);
      setError(null);

      setVoterId((current) => {
        if (current && groupRes.members.some((m) => m.memberId === current)) {
          return current;
        }
        const fromSession = session?.memberId;
        if (fromSession && groupRes.members.some((m) => m.memberId === fromSession)) {
          return fromSession;
        }
        return groupRes.members[0]?.memberId ?? "";
      });

      if (TRIP_STATUSES.has(plansRes.status) && !lockedRef.current) {
        navigate(`/g/${groupId}/trip`, { replace: true });
      }
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.status === 403 ? "Missing or invalid invite link." : err.error);
      } else {
        setError("Could not load plans.");
      }
    } finally {
      setLoading(false);
    }
  }, [groupId, navigate, session?.memberId]);

  useEffect(() => {
    if (!groupId) {
      return;
    }
    captureTokenFromUrl(groupId);
    void loadData();
  }, [groupId, loadData]);

  useEffect(() => {
    if (!lockedBanner || !groupId) {
      return undefined;
    }
    const timer = window.setTimeout(() => {
      navigate(`/g/${groupId}/trip`, { replace: true });
    }, 2000);
    return () => window.clearTimeout(timer);
  }, [lockedBanner, groupId, navigate]);

  // Poll every 4 s while status is PLANNING
  useEffect(() => {
    if (!groupId || plansData?.status !== "PLANNING") {
      return undefined;
    }
    const interval = window.setInterval(async () => {
      try {
        const res = await getPlans(groupId);
        setPlansData(res);
        if (TRIP_STATUSES.has(res.status) && !lockedRef.current) {
          navigate(`/g/${groupId}/trip`, { replace: true });
        }
      } catch (err) {
        if (err instanceof ApiError) {
          setError(err.error);
        }
      }
    }, 4000);
    return () => window.clearInterval(interval);
  }, [groupId, navigate, plansData?.status]);

  // Ensure selectedLabel matches an existing plan when plans_ready loads
  useEffect(() => {
    const plans = plansData?.planSet?.plans;
    if (!plans || plans.length === 0) {
      return;
    }
    if (!plans.some((p) => p.label === selectedLabel)) {
      const safest = plans.find((p) => p.label === "safest");
      setSelectedLabel(safest ? "safest" : plans[0].label);
    }
  }, [plansData?.planSet?.plans, selectedLabel]);

  async function handleReplan() {
    if (!groupId) {
      return;
    }
    setError(null);
    setReplanning(true);
    try {
      await startPlanning(groupId);
      setTally(null);
      setPlansData((prev) => ({ status: "PLANNING", planSet: prev?.planSet ?? null }));
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.error);
      } else {
        setError("Could not restart planning.");
      }
    } finally {
      setReplanning(false);
    }
  }

  async function handleVote(choice: VoteChoice) {
    if (!groupId || !voterId) {
      return;
    }
    setError(null);
    setSubmittingVote(true);
    try {
      const res = await vote(groupId, { memberId: voterId, choice });
      setTally(res);

      if (res.locked) {
        lockedRef.current = true;
        setLockedBanner(true);
        setPlansData((prev) => (prev ? { ...prev, status: "LOCKED" } : prev));
        return;
      }

      if (!plansData?.planSet?.feasible && choice.startsWith("offer:") && res.votes >= res.of) {
        const refreshed = await getPlans(groupId);
        setPlansData(refreshed);
        setTally(null);
      }
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.status === 409) {
          setError("Voting closed — refreshing latest group status.");
          await loadData();
        } else {
          setError(err.error);
        }
      } else {
        setError("Could not submit vote. Please try again.");
      }
    } finally {
      setSubmittingVote(false);
    }
  }

  const formatChoice = useCallback(
    (choice: string) => {
      if (choice.startsWith("offer:")) {
        const idx = Number(choice.slice("offer:".length));
        const offer = plansData?.planSet?.offers[idx];
        if (offer) {
          const name = memberNames.get(offer.member) ?? offer.member;
          return `${name}'s offer`;
        }
      }
      return choice;
    },
    [memberNames, plansData?.planSet?.offers]
  );

  if (loading && !plansData) {
    return (
      <div className="card">
        <Spinner label="Loading plans..." />
      </div>
    );
  }

  if (!plansData) {
    return (
      <div className="card stack-md">
        <ErrorBanner message={error ?? "Plans unavailable."} />
        <Link to={`/g/${groupId}`} className="btn btn-secondary">
          Back to group
        </Link>
      </div>
    );
  }

  const { status, planSet, lastError } = plansData;
  const selectedPlan = planSet?.plans.find((p) => p.label === selectedLabel) ?? planSet?.plans[0] ?? null;

  return (
    <div className="stack-md">
      <div className="row-between">
        <div>
          <h1>{groupName}</h1>
          <Link to={`/g/${groupId}`} className="muted">
            ← Back to group home
          </Link>
        </div>
        <StatusPill status={status} />
      </div>

      <ErrorBanner message={error} />

      {status === "PLANNING" ? <PlanningChecklist /> : null}

      {status === "PLANNING_FAILED" ? (
        <section className="card stack-md">
          <ErrorBanner message={lastError ?? "Planning failed. Please try again."} />
          {session?.isOrganiser ? (
            <div className="row-wrap">
              <Button variant="primary" onClick={handleReplan} disabled={replanning}>
                {replanning ? "Starting..." : "Try again"}
              </Button>
            </div>
          ) : (
            <p className="muted" style={{ margin: 0 }}>
              Ask the group organiser to retry planning.
            </p>
          )}
        </section>
      ) : null}

      {status === "STALE_PLANS" ? (
        <section className="card stack-md">
          <div className="info-banner stack-sm">
            <strong>Someone changed their preferences</strong>
            <span className="muted">
              The current plans may no longer match everyone&apos;s constraints.
            </span>
          </div>
          {session?.isOrganiser ? (
            <div className="row-wrap">
              <Button variant="primary" onClick={handleReplan} disabled={replanning}>
                {replanning ? "Re-planning..." : "Re-plan"}
              </Button>
            </div>
          ) : null}
        </section>
      ) : null}

      {status === "COLLECTING" ? (
        <section className="card stack-md">
          <p style={{ margin: 0 }}>Planning hasn&apos;t started yet.</p>
          <div className="row-wrap">
            <Link to={`/g/${groupId}`} className="btn btn-primary">
              Go to group home
            </Link>
          </div>
        </section>
      ) : null}

      {status !== "PLANNING" && planSet ? (
        <>
          <ExplanationCard planSet={planSet} />

          {planSet.feasible ? (
            <>
              <section className="stack-sm">
                <h2 style={{ fontSize: "1.1rem" }}>Compare 4 group plans</h2>
                <div className="plan-grid">
                  {planSet.plans.map((plan) => (
                    <PlanCard
                      key={plan.label}
                      plan={plan}
                      selected={selectedPlan?.label === plan.label}
                      memberNames={memberNames}
                      onSelect={() => setSelectedLabel(plan.label)}
                    />
                  ))}
                </div>
              </section>

              {selectedPlan ? <PlanDetail plan={selectedPlan} memberNames={memberNames} /> : null}

              <VotingPanel
                members={members}
                voterId={voterId}
                sessionMemberId={session?.memberId}
                onVoterChange={setVoterId}
                selectedLabel={selectedPlan?.label ?? null}
                feasible={true}
                tally={tally}
                locked={lockedBanner}
                submitting={submittingVote}
                formatChoice={formatChoice}
                onVote={handleVote}
              />
            </>
          ) : (
            <>
              <VotingPanel
                members={members}
                voterId={voterId}
                sessionMemberId={session?.memberId}
                onVoterChange={setVoterId}
                selectedLabel={null}
                feasible={false}
                tally={tally}
                locked={lockedBanner}
                submitting={submittingVote}
                formatChoice={formatChoice}
                onVote={handleVote}
              />

              <OfferList
                planSet={planSet}
                memberNames={memberNames}
                disabled={submittingVote || lockedBanner || !voterId}
                onVote={handleVote}
              />
            </>
          )}
        </>
      ) : null}
    </div>
  );
}
