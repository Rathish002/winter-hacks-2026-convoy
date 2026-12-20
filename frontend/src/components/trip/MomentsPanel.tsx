import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import citiesData from "@contracts/cities.json";
import hubsData from "@contracts/hubs.json";
import type { Hub, LiveJourney, Moment, MomentEvent, MomentImageType } from "@contracts/types";
import { ApiError, createMomentUpload, getMoments, postMoment, uploadMomentPhoto } from "../../api/client";
import { formatIstDateTime, formatIstTime } from "../../utils/format";
import { ErrorBanner } from "../ErrorBanner";

interface MomentsPanelProps {
  groupId: string;
  journeys: LiveJourney[];
  currentMemberId?: string;
  nowEpoch: number;
  onNotify: (msg: string) => void;
}

const TEXT_MAX = 140;
const STOP_MAX = 60;
const MAX_BYTES = 5 * 1024 * 1024;
const IMAGE_TYPES: MomentImageType[] = ["image/jpeg", "image/png"];
const POLL_MS = 20000;

const EVENT_ICON: Record<MomentEvent, string> = {
  hub: "📍",
  delay: "⏱",
  fog: "🌫",
  reroute: "🔀",
  arrived: "🏁",
};

type Filter = "all" | "member" | "converge";

const AVATAR_COLOURS = ["#1F4E79", "#3C8D5A", "#B5562B", "#6B4FA0", "#2C7A8C", "#A23B6B"];

function avatarColour(memberId: string): string {
  let h = 0;
  for (const ch of memberId) {
    h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  }
  return AVATAR_COLOURS[h % AVATAR_COLOURS.length];
}

function agoLabel(ts: number, nowEpoch: number): string {
  const min = Math.max(0, Math.round((nowEpoch - ts) / 60));
  if (min < 1) {
    return "just now";
  }
  if (min < 60) {
    return `${min} min ago`;
  }
  if (min < 24 * 60) {
    return `${Math.floor(min / 60)} h ago`;
  }
  return formatIstDateTime(ts);
}

/** Stops a traveller is likely at: their origin city, the hubs on their route, and Goa. */
function stopSuggestions(journey: LiveJourney | undefined): string[] {
  if (!journey) {
    return ["Goa"];
  }
  const routes = hubsData.routes as Record<string, Hub[]>;
  const hubs = routes[`${journey.origin}-${journey.mode}`] ?? [];
  const city = (citiesData as Record<string, { name: string }>)[journey.origin]?.name;
  const real = (journey.fogAhead ?? []).map((fp) => fp.name); // live mode: the real stops ahead (routes.json)
  const names = [city, ...real, ...hubs.map((h) => h.name.replace(/\s+Jn$/i, "")), "Goa"];
  return [...new Set(names.filter((s): s is string => Boolean(s)))];
}

function hubName(code: string | null | undefined): string {
  if (!code) {
    return "";
  }
  for (const route of Object.values(hubsData.routes)) {
    const found = route.find((h) => h.code === code);
    if (found) {
      return found.name.replace(/\s+Jn$/i, "");
    }
  }
  return "";
}

export function MomentsPanel({ groupId, journeys, currentMemberId, nowEpoch, onNotify }: MomentsPanelProps) {
  const [moments, setMoments] = useState<Moment[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>("all");

  const [authorId, setAuthorId] = useState(() => currentMemberId || journeys[0]?.memberId || "");
  const me = journeys.find((j) => j.memberId === authorId);
  const [text, setText] = useState("");
  const [stop, setStop] = useState(() => hubName(me?.nextHub));
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<string | null>(null);
  const [posting, setPosting] = useState(false);
  const [postError, setPostError] = useState<string | null>(null);
  const fileInput = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (currentMemberId) {
      setAuthorId(currentMemberId);
    }
  }, [currentMemberId]);

  const load = useCallback(async () => {
    try {
      const res = await getMoments(groupId);
      setMoments(res.moments);
      setLoadError(null);
    } catch (err) {
      setLoadError(err instanceof ApiError ? err.error : "Could not load moments.");
    }
  }, [groupId]);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(), POLL_MS);
    return () => window.clearInterval(timer);
  }, [load]);

  useEffect(() => () => {
    if (preview) {
      URL.revokeObjectURL(preview);
    }
  }, [preview]);

  const suggestions = useMemo(() => stopSuggestions(me), [me]);
  const shown = (moments ?? []).filter((m) => filter === "all" || m.source === filter);
  const canPost = Boolean(authorId) && !posting && (text.trim().length > 0 || file !== null);

  function pickFile(f: File | null) {
    setPostError(null);
    if (!f) {
      return;
    }
    if (!IMAGE_TYPES.includes(f.type as MomentImageType)) {
      setPostError("Photos must be JPEG or PNG.");
      return;
    }
    if (f.size > MAX_BYTES) {
      setPostError(`That photo is ${(f.size / 1024 / 1024).toFixed(1)} MB; the limit is 5 MB.`);
      return;
    }
    setFile(f);
    setPreview(URL.createObjectURL(f));
  }

  function clearPhoto() {
    setFile(null);
    setPreview(null);
    if (fileInput.current) {
      fileInput.current.value = "";
    }
  }

  async function handlePost() {
    if (!canPost) {
      return;
    }
    setPosting(true);
    setPostError(null);
    try {
      let momentId: string | undefined;
      let photoKey: string | undefined;
      if (file) {
        const up = await createMomentUpload(groupId, { memberId: authorId, contentType: file.type as MomentImageType });
        await uploadMomentPhoto(up, file);
        momentId = up.momentId;
        photoKey = up.photoKey;
      }
      const created = await postMoment(groupId, {
        memberId: authorId,
        text: text.trim(),
        stop: stop.trim() || null,
        ...(momentId ? { momentId, photoKey } : {}),
      });
      setMoments((prev) => [created, ...(prev ?? []).filter((m) => m.momentId !== created.momentId)]);
      setText("");
      clearPhoto();
      onNotify("Moment shared with the group.");
    } catch (err) {
      setPostError(err instanceof ApiError ? err.error : "Could not share this moment.");
    } finally {
      setPosting(false);
    }
  }

  return (
    <section className="moments-panel" aria-label="Moments">
      <header className="moments-head">
        <div>
          <span className="dock-kicker">Moments</span>
          <h2>The trip, as it happens</h2>
          <p className="muted">Photos and notes from the group, plus live updates from Converge.</p>
        </div>
      </header>

      <div className="moment-composer">
        <div className="composer-row">
          <span className="moment-avatar" style={{ background: avatarColour(authorId || "x") }} aria-hidden>
            {(me?.name ?? "?").slice(0, 1)}
          </span>
          <div className="composer-body">
            {!currentMemberId ? (
              <select
                className="select composer-author"
                aria-label="Posting as"
                value={authorId}
                onChange={(e) => setAuthorId(e.target.value)}
              >
                {journeys.map((j) => (
                  <option key={j.memberId} value={j.memberId}>
                    Posting as {j.name}
                  </option>
                ))}
              </select>
            ) : null}
            <textarea
              className="composer-text"
              placeholder={`What's happening, ${me?.name ?? "traveller"}?`}
              maxLength={TEXT_MAX}
              rows={2}
              value={text}
              onChange={(e) => setText(e.target.value)}
            />
            {preview ? (
              <div className="composer-preview">
                <img src={preview} alt="Selected photo preview" />
                <button type="button" onClick={clearPhoto} aria-label="Remove photo">
                  ✕
                </button>
              </div>
            ) : null}
          </div>
        </div>

        <div className="composer-tools">
          <label className="composer-stop">
            <span aria-hidden>📍</span>
            <input
              list="moment-stops"
              placeholder="Current stop"
              maxLength={STOP_MAX}
              value={stop}
              onChange={(e) => setStop(e.target.value)}
            />
            <datalist id="moment-stops">
              {suggestions.map((s) => (
                <option key={s} value={s} />
              ))}
            </datalist>
          </label>
          <button type="button" className="composer-photo" onClick={() => fileInput.current?.click()}>
            📷 Photo
          </button>
          <input
            ref={fileInput}
            type="file"
            accept="image/jpeg,image/png"
            hidden
            onChange={(e) => pickFile(e.target.files?.[0] ?? null)}
          />
          <span className={`composer-count${text.length > TEXT_MAX - 20 ? " is-near" : ""}`}>
            {text.length}/{TEXT_MAX}
          </span>
          <button type="button" className="composer-post" disabled={!canPost} onClick={() => void handlePost()}>
            {posting ? "Sharing..." : "Share"}
          </button>
        </div>
        <ErrorBanner message={postError} />
      </div>

      <div className="moment-filters" role="tablist" aria-label="Filter moments">
        {(
          [
            ["all", "All"],
            ["member", "People"],
            ["converge", "Converge updates"],
          ] as Array<[Filter, string]>
        ).map(([key, label]) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={filter === key}
            className={`moment-filter${filter === key ? " is-active" : ""}`}
            onClick={() => setFilter(key)}
          >
            {label}
          </button>
        ))}
      </div>

      <ErrorBanner message={loadError} />

      {moments === null ? (
        <p className="muted">Loading moments…</p>
      ) : shown.length === 0 ? (
        <div className="moments-empty">
          <span aria-hidden>📸</span>
          <p>No moments yet. Share the first one!</p>
        </div>
      ) : (
        <ol className="moment-feed">
          {shown.map((m) =>
            m.source === "converge" ? (
              <li key={m.momentId} className={`moment-auto event-${m.event ?? "hub"}`}>
                <span className="moment-auto-icon" aria-hidden>
                  {EVENT_ICON[m.event ?? "hub"]}
                </span>
                <div className="moment-auto-body">
                  <span>{m.text}</span>
                  <span className="moment-meta">
                    Converge · {formatIstTime(m.ts)} · {agoLabel(m.ts, nowEpoch)}
                  </span>
                </div>
              </li>
            ) : (
              <li key={m.momentId} className="moment-card">
                <div className="moment-card-head">
                  <span className="moment-avatar" style={{ background: avatarColour(m.memberId) }} aria-hidden>
                    {m.name.slice(0, 1)}
                  </span>
                  <div>
                    <strong>{m.name}</strong>
                    <span className="moment-meta">
                      {m.stop ? `📍 ${m.stop} · ` : ""}
                      {agoLabel(m.ts, nowEpoch)}
                    </span>
                  </div>
                </div>
                {m.text ? <p className="moment-text">{m.text}</p> : null}
                {m.photoUrl ? (
                  <a href={m.photoUrl} target="_blank" rel="noreferrer" className="moment-photo">
                    <img src={m.photoUrl} alt={m.text || `Photo from ${m.name}`} loading="lazy" />
                  </a>
                ) : null}
              </li>
            )
          )}
        </ol>
      )}
    </section>
  );
}
