import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import type { CreateGroupResponse } from "@contracts/types";
import { ApiError, createGroup } from "../api/client";
import { Button } from "../components/Button";
import { ErrorBanner } from "../components/ErrorBanner";
import { Field } from "../components/Field";
import { Toast } from "../components/Toast";
import { setSession } from "../session";
import { istLocalInputToIso } from "../utils/format";

export function CreateGroup() {
  const [name, setName] = useState("NYE in Goa");
  const [event, setEvent] = useState("New Year party");
  const [arriveFrom, setArriveFrom] = useState("2026-12-22T00:00");
  const [arriveTo, setArriveTo] = useState("2026-12-24T23:00");
  const [meetupTarget, setMeetupTarget] = useState("2026-12-23T20:00");
  const [quorum, setQuorum] = useState(2);
  const [organiserName, setOrganiserName] = useState("");
  const [organiserEmail, setOrganiserEmail] = useState("");

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<CreateGroupResponse | null>(null);
  const [toast, setToast] = useState<string | null>(null);

  async function handleSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setError(null);

    if (!name.trim() || !organiserName.trim() || !organiserEmail.trim()) {
      setError("Please fill in the trip name, your name, and your email.");
      return;
    }

    const arriveFromIso = istLocalInputToIso(arriveFrom);
    const arriveToIso = istLocalInputToIso(arriveTo);
    const meetupIso = meetupTarget ? istLocalInputToIso(meetupTarget) : undefined;

    if (new Date(arriveToIso).getTime() <= new Date(arriveFromIso).getTime()) {
      setError("Arrival window end must be after the start.");
      return;
    }

    setSubmitting(true);
    try {
      const res = await createGroup({
        name: name.trim(),
        destination: "GOA",
        event: event.trim() || undefined,
        arriveFrom: arriveFromIso,
        arriveTo: arriveToIso,
        meetupTarget: meetupIso,
        quorum,
        organiserName: organiserName.trim(),
        organiserEmail: organiserEmail.trim(),
        frontendUrl: window.location.origin,
      });
      setSession(res.groupId, { token: res.inviteToken, isOrganiser: true });
      setCreated(res);
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.error);
      } else {
        setError("Could not create the group. Please try again.");
      }
    } finally {
      setSubmitting(false);
    }
  }

  async function copyInvite() {
    if (!created) {
      return;
    }
    try {
      await navigator.clipboard.writeText(created.inviteUrl);
      setToast("Invite link copied to clipboard.");
    } catch {
      setToast("Copy the link manually from the box above.");
    }
  }

  if (created) {
    return (
      <section className="card stack-md">
        <h1>Group created</h1>
        <p className="muted" style={{ margin: 0 }}>
          Share this invite link with your friends so they can add their city, budget, and preferences.
        </p>

        <div className="invite-box">
          <span className="invite-url">{created.inviteUrl}</span>
          <Button variant="secondary" onClick={copyInvite}>
            Copy
          </Button>
        </div>

        <div className="row-wrap">
          <Link to={`/g/${created.groupId}`} className="btn btn-primary">
            Open group home
          </Link>
          <Link to={`/g/${created.groupId}/join`} className="btn btn-secondary">
            Add my preferences
          </Link>
        </div>

        <Toast message={toast} onDismiss={() => setToast(null)} />
      </section>
    );
  }

  return (
    <section className="card stack-md">
      <div>
        <h1>Start a Goa trip</h1>
        <p className="muted" style={{ margin: "4px 0 0" }}>
          All dates and times below are in IST (Asia/Kolkata).
        </p>
      </div>

      <ErrorBanner message={error} />

      <form onSubmit={handleSubmit} className="stack-md">
        <div className="grid-2">
          <Field id="trip-name" label="Trip name">
            <input
              id="trip-name"
              className="input"
              type="text"
              required
              maxLength={80}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </Field>

          <Field id="trip-event" label="Occasion (optional)">
            <input
              id="trip-event"
              className="input"
              type="text"
              maxLength={120}
              value={event}
              onChange={(e) => setEvent(e.target.value)}
              placeholder="e.g. New Year party"
            />
          </Field>
        </div>

        <div className="grid-2">
          <Field id="arrive-from" label="Arrival window starts (IST)">
            <input
              id="arrive-from"
              className="input"
              type="datetime-local"
              required
              value={arriveFrom}
              onChange={(e) => setArriveFrom(e.target.value)}
            />
          </Field>

          <Field id="arrive-to" label="Arrival window ends (IST)">
            <input
              id="arrive-to"
              className="input"
              type="datetime-local"
              required
              value={arriveTo}
              onChange={(e) => setArriveTo(e.target.value)}
            />
          </Field>
        </div>

        <div className="grid-2">
          <Field id="meetup-target" label="Target meetup time (IST)" hint="Optional — defaults to window end.">
            <input
              id="meetup-target"
              className="input"
              type="datetime-local"
              value={meetupTarget}
              onChange={(e) => setMeetupTarget(e.target.value)}
            />
          </Field>

          <Field id="quorum" label="Minimum friends needed (quorum)" hint="Between 2 and 12 people.">
            <input
              id="quorum"
              className="input"
              type="number"
              min={2}
              max={12}
              required
              value={quorum}
              onChange={(e) => setQuorum(Math.max(2, Math.min(12, Number(e.target.value) || 2)))}
            />
          </Field>
        </div>

        <div className="grid-2">
          <Field id="organiser-name" label="Your name">
            <input
              id="organiser-name"
              className="input"
              type="text"
              required
              maxLength={40}
              value={organiserName}
              onChange={(e) => setOrganiserName(e.target.value)}
              placeholder="Arjun"
            />
          </Field>

          <Field id="organiser-email" label="Your email" hint="Used for trip delay & Plan B alerts.">
            <input
              id="organiser-email"
              className="input"
              type="email"
              required
              value={organiserEmail}
              onChange={(e) => setOrganiserEmail(e.target.value)}
              placeholder="arjun@example.com"
            />
          </Field>
        </div>

        <div className="row-wrap">
          <Button type="submit" disabled={submitting}>
            {submitting ? "Creating..." : "Create group & get invite link"}
          </Button>
          <Link to="/" className="btn btn-ghost">
            Cancel
          </Link>
        </div>
      </form>
    </section>
  );
}
