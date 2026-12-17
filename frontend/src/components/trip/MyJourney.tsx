import { useEffect, useRef, useState } from "react";
import type { CheckinStatus, LiveJourney } from "@contracts/types";
import { ApiError, recordBooking, sendSignal } from "../../api/client";
import { Button } from "../Button";
import { ErrorBanner } from "../ErrorBanner";
import { Field } from "../Field";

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
  const [confirmingArrival, setConfirmingArrival] = useState(false);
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

  useEffect(() => {
    if (!sharingLocation || !journey) {
      return undefined;
    }

    const sendGps = () => {
      if (document.hidden || !("geolocation" in navigator)) {
        return;
      }
      navigator.geolocation.getCurrentPosition(
        async (pos) => {
          try {
            await sendSignal(groupId, journey.memberId, {
              type: "gps",
              lat: pos.coords.latitude,
              lon: pos.coords.longitude,
            });
            await onUpdated();
          } catch {
            // Silently ignore periodic GPS background failures; user stays informed on foreground checks.
          }
        },
        () => {
          setError("Location permission denied or unavailable.");
          setSharingLocation(false);
        },
        { enableHighAccuracy: false, timeout: 10000 }
      );
    };

    const handleVisibility = () => {
      if (document.hidden) {
        setSharingLocation(false);
      }
    };

    sendGps();
    geoTimer.current = window.setInterval(sendGps, 5 * 60 * 1000);
    document.addEventListener("visibilitychange", handleVisibility);

    return () => {
      if (geoTimer.current !== null) {
        window.clearInterval(geoTimer.current);
      }
      document.removeEventListener("visibilitychange", handleVisibility);
    };
  }, [sharingLocation, groupId, journey, onUpdated]);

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

  async function handleCheckin(status: CheckinStatus) {
    if (!journey) {
      return;
    }
    setError(null);
    setBusy(true);
    try {
      await sendSignal(groupId, journey.memberId, { type: "checkin", status });
      onNotify(`Checked in as "${status}".`);
      await onUpdated();
    } catch (err) {
      setError(err instanceof ApiError ? err.error : "Could not send check-in.");
    } finally {
      setBusy(false);
    }
  }

  async function handleArrived() {
    if (!journey) {
      return;
    }
    setError(null);
    setBusy(true);
    try {
      await sendSignal(groupId, journey.memberId, { type: "arrived" });
      setConfirmingArrival(false);
      onNotify("Marked as arrived in Goa!");
      await onUpdated();
    } catch (err) {
      setError(err instanceof ApiError ? err.error : "Could not record arrival.");
    } finally {
      setBusy(false);
    }
  }

  const beforeDepart = nowEpoch < journey.depart && journey.status === "PLANNED";
  const isFinished = journey.status === "ARRIVED" || journey.status === "CANCELLED";

  return (
    <section className="card stack-md">
      <div className="row-between">
        <h2 style={{ fontSize: "1.1rem" }}>My journey ({journey.name})</h2>
        <span className="muted">{journey.optionId}</span>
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
        <div className="row-wrap">
          <Button variant="primary" disabled={busy} onClick={handleBook}>
            I booked this
          </Button>
        </div>
      ) : null}

      {!isFinished ? (
        <div className="stack-sm">
          <div className="row-wrap">
            <Button variant="secondary" disabled={busy} onClick={() => handleCheckin("moving")}>
              Moving
            </Button>
            <Button variant="secondary" disabled={busy} onClick={() => handleCheckin("crawling")}>
              Crawling
            </Button>
            <Button variant="secondary" disabled={busy} onClick={() => handleCheckin("stuck")}>
              Stuck
            </Button>

            {confirmingArrival ? (
              <>
                <Button variant="primary" disabled={busy} onClick={handleArrived}>
                  Confirm arrived
                </Button>
                <Button variant="ghost" disabled={busy} onClick={() => setConfirmingArrival(false)}>
                  Cancel
                </Button>
              </>
            ) : (
              <Button variant="primary" disabled={busy} onClick={() => setConfirmingArrival(true)}>
                I&apos;ve arrived
              </Button>
            )}
          </div>

          <label className="checkbox-row" htmlFor="share-location-toggle">
            <input
              id="share-location-toggle"
              type="checkbox"
              role="switch"
              checked={sharingLocation}
              disabled={busy || !("geolocation" in navigator)}
              onChange={(e) => setSharingLocation(e.target.checked)}
            />
            <span>Share my location every 5 min (stops when tab is hidden)</span>
          </label>
        </div>
      ) : (
        <p className="muted" style={{ margin: 0 }}>
          Journey status: <strong>{journey.status}</strong>.
        </p>
      )}
    </section>
  );
}
