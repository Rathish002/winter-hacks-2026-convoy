import { useEffect, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import citiesData from "@contracts/cities.json";
import {
  CITY_CODES,
  MODES,
  type CityCode,
  type Mode,
  type Relaxation,
  type SubmitMemberResponse,
  type Weights,
} from "@contracts/types";
import { ApiError, submitMember } from "../api/client";
import { Button } from "../components/Button";
import { ErrorBanner } from "../components/ErrorBanner";
import { Field } from "../components/Field";
import { StatusPill } from "../components/StatusPill";
import { captureTokenFromUrl, updateSession } from "../session";
import { formatInr } from "../utils/format";

const RELAX_LABELS: Array<{ key: Relaxation; label: string }> = [
  { key: "noOvernight", label: "I'd travel overnight if it helps" },
  { key: "budget+15%", label: "I could stretch my budget 15%" },
  { key: "modes+flight", label: "I'd fly if needed" },
  { key: "modes+bus", label: "I'd take a bus if needed" },
  { key: "modes+train", label: "I'd take a train if needed" },
];

const MODE_LABELS: Record<Mode, string> = {
  flight: "Flight",
  train: "Train",
  bus: "Bus",
};

type WeightKey = keyof Weights;

function adjustWeights(current: Weights, changed: WeightKey, rawValue: number): Weights {
  const clamped = Math.max(0, Math.min(100, Math.round(rawValue)));
  const remaining = 100 - clamped;
  const others = (["cost", "time", "comfort"] as WeightKey[]).filter((k) => k !== changed);
  const [first, second] = others;
  const otherSum = current[first] + current[second];

  let firstVal: number;
  if (otherSum === 0) {
    firstVal = Math.floor(remaining / 2);
  } else {
    firstVal = Math.max(0, Math.min(remaining, Math.round((current[first] / otherSum) * remaining)));
  }
  const secondVal = remaining - firstVal;

  return {
    ...current,
    [changed]: clamped,
    [first]: firstVal,
    [second]: secondVal,
  };
}

export function Preferences() {
  const { groupId = "" } = useParams();

  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [origin, setOrigin] = useState<CityCode>("DEL");
  const [budget, setBudget] = useState(5000);
  const [modes, setModes] = useState<Mode[]>([...MODES]);
  const [noOvernight, setNoOvernight] = useState(false);
  const [weights, setWeights] = useState<Weights>({ cost: 40, time: 30, comfort: 30 });
  const [relaxable, setRelaxable] = useState<Relaxation[]>([]);
  const [freeText, setFreeText] = useState("");

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<SubmitMemberResponse | null>(null);
  const [followUpAnswer, setFollowUpAnswer] = useState("");

  useEffect(() => {
    if (groupId) {
      captureTokenFromUrl(groupId);
    }
  }, [groupId]);

  function toggleMode(mode: Mode) {
    setModes((prev) => {
      if (prev.includes(mode)) {
        return prev.length > 1 ? prev.filter((m) => m !== mode) : prev;
      }
      return [...prev, mode];
    });
  }

  function toggleRelaxable(item: Relaxation) {
    setRelaxable((prev) => (prev.includes(item) ? prev.filter((r) => r !== item) : [...prev, item]));
  }

  async function sendPreferences(textOverride?: string) {
    if (!groupId) {
      return;
    }
    setError(null);

    if (!name.trim()) {
      setError("Please enter your name.");
      return;
    }
    if (budget < 1 || budget > 200000) {
      setError("Budget must be between ₹1 and ₹2,00,000.");
      return;
    }

    const nextFreeText = (textOverride ?? freeText).trim();
    setSubmitting(true);
    try {
      const res = await submitMember(groupId, {
        name: name.trim(),
        email: email.trim() || undefined,
        origin,
        budget: Math.round(budget),
        modes,
        noOvernight,
        weights,
        relaxable,
        freeText: nextFreeText || undefined,
      });
      updateSession(groupId, { memberId: res.memberId });
      setResult(res);
      if (textOverride !== undefined) {
        setFreeText(nextFreeText);
        setFollowUpAnswer("");
      }
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.error);
      } else {
        setError("Could not save preferences. Please try again.");
      }
    } finally {
      setSubmitting(false);
    }
  }

  function handleSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    void sendPreferences();
  }

  function handleFollowUpSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!followUpAnswer.trim()) {
      return;
    }
    const combined = `${freeText.trim()}\nFollow-up answer: ${followUpAnswer.trim()}`.trim().slice(0, 1500);
    void sendPreferences(combined);
  }

  return (
    <div className="stack-md">
      <section className="card stack-md">
        <div className="row-between">
          <h1>Your travel preferences</h1>
          <Link to={`/g/${groupId}`} className="btn btn-ghost">
            Back to group
          </Link>
        </div>

        <ErrorBanner message={error} />

        <form onSubmit={handleSubmit} className="stack-md">
          <div className="grid-2">
            <Field id="pref-name" label="Your name">
              <input
                id="pref-name"
                className="input"
                type="text"
                required
                maxLength={40}
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Rohan"
              />
            </Field>

            <Field id="pref-email" label="Email (optional)" hint="Receive delay & Plan B alerts.">
              <input
                id="pref-email"
                className="input"
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="rohan@example.com"
              />
            </Field>
          </div>

          <div className="grid-2">
            <Field id="pref-origin" label="Starting city">
              <select
                id="pref-origin"
                className="select"
                value={origin}
                onChange={(e) => setOrigin(e.target.value as CityCode)}
              >
                {CITY_CODES.map((code) => (
                  <option key={code} value={code}>
                    {code} — {citiesData[code].name}
                  </option>
                ))}
              </select>
            </Field>

            <Field id="pref-budget" label="Maximum budget (₹)" hint={`Currently ${formatInr(budget)}`}>
              <input
                id="pref-budget"
                className="input"
                type="number"
                min={1}
                max={200000}
                required
                value={budget}
                onChange={(e) => setBudget(Number(e.target.value))}
              />
            </Field>
          </div>

          <fieldset style={{ border: "none", margin: 0, padding: 0 }} className="stack-sm">
            <legend className="field-label">Accepted transport modes</legend>
            <div className="row-wrap">
              {MODES.map((m) => (
                <label key={m} className="checkbox-row" htmlFor={`mode-${m}`}>
                  <input
                    id={`mode-${m}`}
                    type="checkbox"
                    checked={modes.includes(m)}
                    onChange={() => toggleMode(m)}
                  />
                  <span>{MODE_LABELS[m]}</span>
                </label>
              ))}
            </div>
          </fieldset>

          <div>
            <label className="checkbox-row" htmlFor="no-overnight">
              <input
                id="no-overnight"
                type="checkbox"
                role="switch"
                checked={noOvernight}
                onChange={(e) => setNoOvernight(e.target.checked)}
              />
              <span>No overnight travel</span>
            </label>
          </div>

          <div className="stack-sm">
            <div className="row-between">
              <span className="field-label">What matters most? (sums to 100%)</span>
              <span className="muted">Total: {weights.cost + weights.time + weights.comfort}%</span>
            </div>

            {(["cost", "time", "comfort"] as WeightKey[]).map((key) => (
              <div key={key} className="field">
                <label htmlFor={`weight-${key}`} className="row-between" style={{ fontSize: "0.9rem" }}>
                  <span style={{ textTransform: "capitalize" }}>{key}</span>
                  <strong>{weights[key]}%</strong>
                </label>
                <input
                  id={`weight-${key}`}
                  className="slider-input"
                  type="range"
                  min={0}
                  max={100}
                  value={weights[key]}
                  onChange={(e) => setWeights((prev) => adjustWeights(prev, key, Number(e.target.value)))}
                />
              </div>
            ))}
          </div>

          <fieldset style={{ border: "none", margin: 0, padding: 0 }} className="stack-sm">
            <legend className="field-label">Where could you compromise if no plan fits?</legend>
            <div className="stack-sm">
              {RELAX_LABELS.map((item) => (
                <label key={item.key} className="checkbox-row" htmlFor={`relax-${item.key}`}>
                  <input
                    id={`relax-${item.key}`}
                    type="checkbox"
                    checked={relaxable.includes(item.key)}
                    onChange={() => toggleRelaxable(item.key)}
                  />
                  <span>{item.label}</span>
                </label>
              ))}
            </div>
          </fieldset>

          <Field
            id="pref-freetext"
            label="Anything else?"
            hint="Optional — plain English notes (max 1500 characters)."
          >
            <textarea
              id="pref-freetext"
              className="textarea"
              maxLength={1500}
              value={freeText}
              onChange={(e) => setFreeText(e.target.value)}
              placeholder="Anything else? e.g. I can only leave after 3 pm Friday"
            />
          </Field>

          <div className="row-wrap">
            <Button type="submit" disabled={submitting}>
              {submitting ? "Saving..." : "Save my preferences"}
            </Button>
          </div>
        </form>
      </section>

      {result ? (
        <section className="card stack-md" aria-live="polite">
          <div className="row-between">
            <h2>Here&apos;s what we understood</h2>
            <StatusPill status={result.status} />
          </div>

          <div className="info-banner stack-sm">
            <div>
              <strong>Modes:</strong> {result.understood.hard.modes.join(", ")}
            </div>
            <div>
              <strong>Overnight travel:</strong>{" "}
              {result.understood.hard.noOvernight ? "Not allowed" : "Allowed"}
            </div>
            <div>
              <strong>Priorities:</strong> Cost {result.understood.soft.weights.cost}% · Time{" "}
              {result.understood.soft.weights.time}% · Comfort {result.understood.soft.weights.comfort}%
            </div>
            <div>
              <strong>Flexible on:</strong>{" "}
              {result.understood.relaxable.length > 0 ? result.understood.relaxable.join(", ") : "None"}
            </div>
          </div>

          {result.followUp ? (
            <form onSubmit={handleFollowUpSubmit} className="stack-sm">
              <p style={{ margin: 0, fontWeight: 600 }}>{result.followUp}</p>
              <Field id="followup-answer" label="Your answer">
                <input
                  id="followup-answer"
                  className="input"
                  type="text"
                  required
                  value={followUpAnswer}
                  onChange={(e) => setFollowUpAnswer(e.target.value)}
                  placeholder="Type your answer..."
                />
              </Field>
              <div className="row-wrap">
                <Button type="submit" disabled={submitting}>
                  {submitting ? "Updating..." : "Send answer"}
                </Button>
              </div>
            </form>
          ) : (
            <div className="row-wrap">
              <Link to={`/g/${groupId}`} className="btn btn-primary">
                Done — back to group
              </Link>
            </div>
          )}
        </section>
      ) : null}
    </div>
  );
}
