import { useState } from "react";
import fogScenario from "@contracts/fixtures/fog_scenario.json";
import type { SignalRequest } from "@contracts/types";
import { ApiError, sendSignal } from "../../api/client";
import { Button } from "../Button";
import { ErrorBanner } from "../ErrorBanner";

interface DemoPanelProps {
  groupId: string;
  onUpdated: () => Promise<void>;
  onNotify: (msg: string) => void;
}

const USE_MOCKS = import.meta.env.VITE_USE_MOCKS === "true";

export function DemoPanel({ groupId, onUpdated, onNotify }: DemoPanelProps) {
  const [sendingIdx, setSendingIdx] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function handleSendStep(index: number) {
    const step = fogScenario.steps[index];
    if (!step) {
      return;
    }
    setError(null);
    setSendingIdx(index);
    try {
      await sendSignal(groupId, fogScenario.member, step.signal as SignalRequest);
      onNotify(`Sent demo signal: ${step.label}`);
      await onUpdated();
    } catch (err) {
      setError(err instanceof ApiError ? err.error : "Could not send demo signal.");
    } finally {
      setSendingIdx(null);
    }
  }

  async function switchMock(mode: "watch" | "act") {
    window.__convergeMock?.setLive(mode);
    onNotify(`Switched mock live view to ${mode.toUpperCase()}`);
    await onUpdated();
  }

  return (
    <section className="card stack-md">
      <div className="row-between">
        <h2 style={{ fontSize: "1.05rem" }}>Demo replay (?demo=1)</h2>
        {USE_MOCKS ? (
          <div className="row-wrap">
            <Button variant="secondary" onClick={() => void switchMock("watch")}>
              Show WATCH
            </Button>
            <Button variant="danger" onClick={() => void switchMock("act")}>
              Show ACT
            </Button>
          </div>
        ) : null}
      </div>

      <p className="muted" style={{ margin: 0 }}>
        {fogScenario.description}
      </p>

      <ErrorBanner message={error} />

      <ul className="member-list">
        {fogScenario.steps.map((step, idx) => (
          <li key={step.label} className="member-item">
            <div>
              <strong>
                {idx + 1}. {step.label}
              </strong>{" "}
              <span className="muted">(expect {step.expectLevel})</span>
            </div>
            <Button
              variant="secondary"
              disabled={sendingIdx !== null}
              onClick={() => void handleSendStep(idx)}
            >
              {sendingIdx === idx ? "Sending..." : "Send"}
            </Button>
          </li>
        ))}
      </ul>
    </section>
  );
}
