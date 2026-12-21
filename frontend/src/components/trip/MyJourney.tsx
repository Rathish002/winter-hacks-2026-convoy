import { useEffect, useRef, useState } from "react";
import type { CheckinStatus, LiveJourney, Mode } from "@contracts/types";
import { ApiError, recordBooking, sendSignal } from "../../api/client";
import { Button } from "../Button";
import { ErrorBanner } from "../ErrorBanner";
import { Field } from "../Field";
import { formatIstDateTime } from "../../utils/format";

const MODE_ICON: Record<Mode, string> = { flight: "✈", train: "🚆", bus: "🚌" };

const CHECKINS: Array<{ status: CheckinStatus; icon: string; label: string; hint: string }> = [
  { status: "moving", icon: "🟢", label: "Moving", hint: "Normal speed" },
  { status: "crawling", icon: "🐢", label: "Crawling", hint: "Slow, still moving" },
  { status: "stuck", icon: "🛑", label: "Stuck", hint: "Not moving" },
];

// An announced delay is sent as an "official" signal with delaySec; the estimator treats it as a measurement.
const DELAYS: Array<{ sec: number; label: string }> = [
  { sec: 15 * 60, label: "15 min" },
  { sec: 30 * 60, label: "30 min" },
  { sec: 60 * 60, label: "1 h" },
  { sec: 2 * 3600, label: "2 h" },
];

const GPS_TICK_MS = 15 * 1000;
const GPS_HEARTBEAT_MS = 5 * 60 * 1000;
const GPS_MIN_MOVE_KM = 0.3;

interface MyJourneyProps {
  groupId: string;
  journeys: LiveJourney[];
  sessionMemberId?: string;
  nowEpoch: number;
  onUpdated: () => Promise<void>;
  onNotify: (msg: string) => void;
}

export function MyJourney({
  groupId,
  journeys,
  sessionMemberId,
  nowEpoch,
  onUpdated,
  onNotify,
}: MyJourneyProps) {
  const [selectedMemberId, setSelectedMemberId] = useState(
    () => sessionMemberId || journeys[0]?.memberId || ""
  );
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState<"arrived" | "cancelled" | null>(null);
  const [sharingLocation, setSharingLocation] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const geoTimer = useRef<number | null>(null);

  useEffect(() => {
    if (sessionMemberId && journeys.some((j) => j.memberId === sessionMemberId)) {
      setSelectedMemberId(sessionMemberId);
    } else if (!journeys.some((j) => j.memberId === selectedMemberId) && journeys[0]) {
      setSelectedMemberId(journeys[0].memberId);
    }
  }, [journeys, selectedMemberId, sessionMemberId]);

  const journey = journeys.find((j) => j.memberId === selectedMemberId) ?? null;
  const journeyMemberId = journey?.memberId ?? null;
  // Keep the latest refresh callback without restarting the GPS timer (each refresh makes new journey objects).
  const onUpdatedRef = useRef(onUpdated);
  onUpdatedRef.current = onUpdated;

  useEffect(() => {
    if (!sharingLocation || !journeyMemberId) {
      return undefined;
    }

    // watchPosition reports every position change (a moving phone, or a new location in Chrome DevTools > Sensors).
    // A 15 s tick sends a ping when the position moved > 300 m, or every 5 min as a heartbeat while standing still.
    type Fix = { lat: number; lon: number; at: number };
    let latest: Fix | null = null;
    let sent: Fix | null = null;
    let sending = false;
    const movedKm = (a: Fix, b: Fix) =>
      Math.hypot(b.lat - a.lat, (b.lon - a.lon) * Math.cos((a.lat * Math.PI) / 180)) * 111;

    const maybeSend = async () => {
      if (!latest || sending || document.hidden) {
        return;
      }
      const due = !sent || Date.now() - sent.at >= GPS_HEARTBEAT_MS;
      const moved = !sent || movedKm(sent, latest) > GPS_MIN_MOVE_KM;
      if (!due && !moved) {
        return;
      }
      sending = true;
      const fix = { ...latest, at: Date.now() };
      try {
        await sendSignal(groupId, journeyMemberId, { type: "gps", lat: fix.lat, lon: fix.lon });
        sent = fix;
        await onUpdatedRef.current();
      } catch {
        // Ignore background GPS failures; the next tick retries.
      } finally {
        sending = false;
      }
    };

    if (!("geolocation" in navigator)) {
      return undefined;
    }
    const watchId = navigator.geolocation.watchPosition(
      (pos) => {
        latest = { lat: pos.coords.latitude, lon: pos.coords.longitude, at: Date.now() };
        void maybeSend();
      },
      () => {
        setError("Location permission denied or unavailable.");
        setSharingLocation(false);
      },
      { enableHighAccuracy: false, timeout: 10000, maximumAge: 0 }
    );
    geoTimer.current = window.setInterval(() => void maybeSend(), GPS_TICK_MS);

    const handleVisibility = () => {
      if (document.hidden) {
        setSharingLocation(false);
      }
    };

    document.addEventListener("visibilitychange", handleVisibility);

    return () => {
      navigator.geolocation.clearWatch(watchId);
      if (geoTimer.current !== null) {
        window.clearInterval(geoTimer.current);
      }
      document.removeEventListener("visibilitychange", handleVisibility);
    };
  }, [sharingLocation, groupId, journeyMemberId]);

  if (!journey) {
    return null;
  }

  async function handleBook() {
    if (!journey) {
      return;
    }
    setError(null);
    setBusy(true);
    try {
      await recordBooking(groupId, journey.memberId, { optionId: journey.optionId });
      onNotify(`Booking recorded for ${journey.name}.`);
      await onUpdated();
    } catch (err) {
      setError(err instanceof ApiError ? err.error : "Could not record booking.");
    } finally {
      setBusy(false);
    }
  }

  async function send(body: Parameters<typeof sendSignal>[2], done: string) {
    if (!journey) {
      return;
    }
    setError(null);
    setBusy(true);
    try {
      await sendSignal(groupId, journey.memberId, body);
      setConfirming(null);
      onNotify(done);
      await onUpdated();
    } catch (err) {
      setError(err instanceof ApiError ? err.error : "Could not send your update.");
    } finally {
      setBusy(false);
    }
  }

  const beforeDepart = nowEpoch < journey.depart && journey.status === "PLANNED";
  const isFinished = journey.status === "ARRIVED" || journey.status === "CANCELLED";
  const lastStatus = journey.lastSignal?.type === "checkin" ? journey.lastSignal.status : undefined;

  return (
    <section className="my-journey-dock" aria-label="My journey">
      <div className="dock-head">
        <div>
          <span className="dock-kicker">My journey</span>
          <h2>
            {MODE_ICON[journey.mode]} {journey.name} · {journey.origin} → GOA
          </h2>
        </div>
        <span className="dock-ref">{journey.optionId}</span>
      </div>

      {!sessionMemberId ? (
        <Field id="my-journey-member" label="Acting as traveller">
          <select
            id="my-journey-member"
            className="select"
            value={selectedMemberId}
            disabled={busy}
            onChange={(e) => setSelectedMemberId(e.target.value)}
          >
            {journeys.map((j) => (
              <option key={j.memberId} value={j.memberId}>
                {j.name} ({j.origin})
              </option>
            ))}
          </select>
        </Field>
      ) : null}

      <ErrorBanner message={error} />

      {beforeDepart ? (
        <button type="button" className="dock-book" disabled={busy} onClick={handleBook}>
          ✓ I booked this ticket
          <small>Departs {formatIstDateTime(journey.depart)} IST</small>
        </button>
      ) : null}

      {isFinished ? (
        <p className="dock-finished">
          {journey.status === "ARRIVED" ? "🏁 You made it to Goa. Enjoy!" : "✕ This journey was cancelled."}
        </p>
      ) : (
        <>
          <div className="dock-label">How is it going?</div>
          <div className="status-tiles">
            {CHECKINS.map((c) => (
              <button
                key={c.status}
                type="button"
                className={`status-tile tile-${c.status}${lastStatus === c.status ? " is-active" : ""}`}
                disabled={busy}
                aria-pressed={lastStatus === c.status}
                onClick={() => void send({ type: "checkin", status: c.status }, `Checked in: ${c.label}.`)}
              >
                <span className="tile-icon" aria-hidden>
                  {c.icon}
                </span>
                <span className="tile-label">{c.label}</span>
                <span className="tile-hint">{c.hint}</span>
              </button>
            ))}
          </div>

          <div className="dock-label">Board or app shows a delay?</div>
          <div className="delay-quick">
            {DELAYS.map((d) => (
              <button
                key={d.sec}
                type="button"
                className="delay-quick-btn"
                disabled={busy}
                onClick={() =>
                  void send({ type: "official", delaySec: d.sec }, `Reported an announced delay of ${d.label}.`)
                }
              >
                +{d.label}
              </button>
            ))}
          </div>

          <div className="dock-actions">
            {confirming === "arrived" ? (
              <>
                <Button variant="primary" disabled={busy} onClick={() => void send({ type: "arrived" }, "Marked as arrived in Goa!")}>
                  Yes, I&apos;m in Goa
                </Button>
                <Button variant="ghost" disabled={busy} onClick={() => setConfirming(null)}>
                  Not yet
                </Button>
              </>
            ) : confirming === "cancelled" ? (
              <>
                <Button
                  variant="danger"
                  disabled={busy}
                  onClick={() => void send({ type: "cancelled" }, "Cancellation reported. Looking for a Plan B.")}
                >
                  Confirm: my journey is cancelled
                </Button>
                <Button variant="ghost" disabled={busy} onClick={() => setConfirming(null)}>
                  Back
                </Button>
              </>
            ) : (
              <>
                <button type="button" className="dock-arrived" disabled={busy} onClick={() => setConfirming("arrived")}>
                  🏁 I&apos;ve arrived
                </button>
                <button
                  type="button"
                  className="dock-cancel-link"
                  disabled={busy}
                  onClick={() => setConfirming("cancelled")}
                >
                  My {journey.mode} was cancelled
                </button>
              </>
            )}
          </div>

          <label className="dock-switch" htmlFor="share-location-toggle">
            <input
              id="share-location-toggle"
              type="checkbox"
              role="switch"
              checked={sharingLocation}
              disabled={busy || !("geolocation" in navigator)}
              onChange={(e) => setSharingLocation(e.target.checked)}
            />
            <span className="switch-track" aria-hidden />
            <span>
              Share my location every 5 min
              <small>Stops when this tab is hidden</small>
            </span>
          </label>
        </>
      )}
    </section>
  );
}
