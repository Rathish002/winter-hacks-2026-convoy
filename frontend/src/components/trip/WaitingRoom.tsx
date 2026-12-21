import { useState } from "react";
import { Link } from "react-router-dom";
import type { LiveJourney, LiveView, Mode } from "@contracts/types";
import { ApiError, recordBooking } from "../../api/client";
import { formatIstDateTime } from "../../utils/format";

interface WaitingRoomProps {
  groupId: string;
  live: LiveView;
  nowEpoch: number;
  opensAt: number;
  currentMemberId?: string;
  onUpdated: () => Promise<void> | void;
  onNotify: (msg: string) => void;
}

const dayFormatter = new Intl.DateTimeFormat("en-IN", {
  timeZone: "Asia/Kolkata",
  weekday: "short",
  day: "numeric",
  month: "short",
});

const MODE_ICON: Record<Mode, string> = { flight: "✈️", train: "🚆", bus: "🚌" };

const QUIPS = [
  "Your suitcase is judging you. Maybe start packing?",
  "Goa is warming up the beach for you. Literally.",
  "We're keeping an eye on the fog, so you can keep an eye on the snacks.",
  "Practise your beach face. You'll need it soon.",
  "Sunscreen: packed? Chargers: packed? Patience: loading…",
];

/** IST midnight of the first departure day: the live map opens then (same rule as the backend's travel_day_opens_at). */
export function travelDayOpensAt(journeys: LiveJourney[]): number | null {
  const departs = journeys
    .filter((j) => j.status !== "ARRIVED" && j.status !== "CANCELLED" && j.depart)
    .map((j) => j.depart);
  if (departs.length === 0) {
    return null;
  }
  const first = Math.min(...departs);
  return first - ((first + 19800) % 86400);
}

function split(seconds: number): Array<{ value: number; unit: string }> {
  const s = Math.max(0, seconds);
  return [
    { value: Math.floor(s / 86400), unit: "days" },
    { value: Math.floor((s % 86400) / 3600), unit: "hours" },
    { value: Math.floor((s % 3600) / 60), unit: "min" },
  ];
}

export function WaitingRoom({ groupId, live, nowEpoch, opensAt, currentMemberId, onUpdated, onNotify }: WaitingRoomProps) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const quip = QUIPS[Math.floor(nowEpoch / 86400) % QUIPS.length];
  const crew = [...live.journeys].sort((a, b) => a.depart - b.depart);
  const booked = crew.filter((j) => j.status === "BOOKED").length;

  async function handleBook(j: LiveJourney) {
    setError(null);
    setBusy(true);
    try {
      await recordBooking(groupId, j.memberId, { optionId: j.optionId });
      onNotify("Nice! Ticket marked as booked.");
      await onUpdated();
    } catch (err) {
      setError(err instanceof ApiError ? err.error : "Could not record booking.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="waiting-room">
      <section className="waiting-hero">
        <div className="waiting-float" aria-hidden>
          <span>🧳</span>
          <span>🌴</span>
          <span>✈️</span>
        </div>
        <span className="dock-kicker">Plan locked · boarding soon</span>
        <h1 className="waiting-title">Sit tight, adventurers!</h1>
        <p className="waiting-quip">{quip}</p>

        <div className="waiting-countdown" aria-label="Time until the live trip opens">
          {split(opensAt - nowEpoch).map((c) => (
            <div key={c.unit} className="waiting-cell">
              <strong>{c.value}</strong>
              <span>{c.unit}</span>
            </div>
          ))}
        </div>
        <p className="waiting-sub">
          until travel day ({dayFormatter.format(new Date(opensAt * 1000))}). The live trip map opens then, and we'll email
          everyone a reminder.
        </p>
      </section>

      <section className="card stack-md">
        <div className="row-between">
          <h2 style={{ fontSize: "1.1rem" }}>Your travel crew</h2>
          <span className="muted">
            🎟 {booked}/{crew.length} tickets booked
          </span>
        </div>
        {error ? <p className="waiting-error">{error}</p> : null}
        <div className="crew-grid">
          {crew.map((j) => {
            const isMe = j.memberId === currentMemberId;
            const isBooked = j.status === "BOOKED";
            return (
              <div key={j.memberId} className={`crew-card${isMe ? " is-me" : ""}`}>
                <div className="crew-avatar" aria-hidden>
                  {j.name.slice(0, 1).toUpperCase()}
                </div>
                <div className="crew-body">
                  <strong>
                    {j.name}
                    {isMe ? <span className="crew-you">you</span> : null}
                  </strong>
                  <span className="crew-route">
                    {MODE_ICON[j.mode]} {j.origin} → Goa
                  </span>
                  <span className="muted">Leaves {formatIstDateTime(j.depart)} IST</span>
                </div>
                <div className="crew-status">
                  {isBooked ? (
                    <span className="pill pill-green">Booked ✓</span>
                  ) : isMe ? (
                    <button type="button" className="btn btn-primary crew-book" disabled={busy} onClick={() => void handleBook(j)}>
                      I booked my ticket
                    </button>
                  ) : (
                    <span className="pill pill-amber">Not booked yet</span>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </section>

      <p className="waiting-foot muted">
        📬 Joined the room? Your trip alerts arrive by email. On travel day, turn on location sharing so we can warn you
        early if fog slows things down. <Link to={`/g/${groupId}/plans`}>View the locked plan →</Link>
      </p>
    </div>
  );
}
