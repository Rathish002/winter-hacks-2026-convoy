import { useState } from "react";
import type { MemberSummary, PlanLabel, VoteChoice, VoteResponse } from "@contracts/types";
import { Button } from "../Button";
import { Field } from "../Field";

interface VotingPanelProps {
  members: MemberSummary[];
  voterId: string;
  sessionMemberId?: string;
  onVoterChange: (memberId: string) => void;
  selectedLabel: PlanLabel | null;
  feasible: boolean;
  tally: VoteResponse | null;
  locked: boolean;
  submitting: boolean;
  formatChoice?: (choice: string) => string;
  onVote: (choice: VoteChoice) => void;
}

export function VotingPanel({
  members,
  voterId,
  sessionMemberId,
  onVoterChange,
  selectedLabel,
  feasible,
  tally,
  locked,
  submitting,
  formatChoice = (c) => c,
  onVote,
}: VotingPanelProps) {
  const [switchingVoter, setSwitchingVoter] = useState(false);

  const memberName = members.find((m) => m.memberId === voterId)?.name ?? voterId;
  const showSelect = !sessionMemberId || switchingVoter;

  return (
    <section className="card stack-md">
      <div className="row-between">
        <h2 style={{ fontSize: "1.1rem" }}>Group vote</h2>
        {sessionMemberId ? (
          <Button
            variant="ghost"
            disabled={submitting || locked}
            onClick={() => setSwitchingVoter((v) => !v)}
          >
            {switchingVoter ? "Use my profile" : "Switch voter"}
          </Button>
        ) : null}
      </div>

      {showSelect ? (
        <Field id="voter-select" label="Voting as">
          <select
            id="voter-select"
            className="select"
            value={voterId}
            disabled={submitting || locked}
            onChange={(e) => onVoterChange(e.target.value)}
          >
            {members.map((m) => (
              <option key={m.memberId} value={m.memberId}>
                {m.name} ({m.origin})
              </option>
            ))}
          </select>
        </Field>
      ) : (
        <p style={{ margin: 0 }}>
          Voting as <strong>{memberName}</strong>
        </p>
      )}

      {feasible && selectedLabel ? (
        <div className="row-wrap">
          <Button
            variant="primary"
            disabled={submitting || locked || !voterId}
            onClick={() => onVote(selectedLabel)}
          >
            {submitting ? "Submitting..." : `Vote for this plan (${selectedLabel})`}
          </Button>
          <Button
            variant="danger"
            disabled={submitting || locked || !voterId}
            onClick={() => onVote("veto")}
          >
            Veto
          </Button>
        </div>
      ) : null}

      {tally ? (
        <div className="stack-sm" aria-live="polite">
          <div className="muted">
            Tally: <strong>{tally.votes}</strong> of <strong>{tally.of}</strong> voted
            {tally.winner ? ` · leading: ${formatChoice(tally.winner)}` : ""}
          </div>
          <div className="tally-list">
            {Object.entries(tally.tally).map(([choice, count]) => (
              <span key={choice} className="tally-chip">
                {formatChoice(choice)}: {count}
              </span>
            ))}
          </div>
        </div>
      ) : null}

      {locked ? (
        <div className="locked-banner" role="status">
          Plan locked! Taking you to the live trip dashboard…
        </div>
      ) : null}
    </section>
  );
}
