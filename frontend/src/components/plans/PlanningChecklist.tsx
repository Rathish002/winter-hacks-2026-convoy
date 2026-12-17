import { useEffect, useState } from "react";
import { Spinner } from "../Spinner";

const STEPS = [
  "Options",
  "Weather risk",
  "Optimising",
  "Negotiating",
  "Explaining",
];

export function PlanningChecklist() {
  const [activeIndex, setActiveIndex] = useState(0);

  useEffect(() => {
    const timer = window.setInterval(() => {
      setActiveIndex((prev) => (prev + 1 < STEPS.length ? prev + 1 : prev));
    }, 650);
    return () => window.clearInterval(timer);
  }, []);

  return (
    <section className="card stack-md" aria-live="polite">
      <div className="row-between">
        <h1>Finding the best plan…</h1>
        <Spinner label="Working" />
      </div>
      <p className="muted" style={{ margin: 0 }}>
        Checking timetables, live winter fog visibility, and group constraints.
      </p>
      <ol className="checklist">
        {STEPS.map((step, idx) => {
          const stateClass =
            idx < activeIndex ? "is-done" : idx === activeIndex ? "is-active" : "";
          const prefix = idx < activeIndex ? "✓" : idx === activeIndex ? "…" : "○";
          return (
            <li key={step} className={`checklist-step ${stateClass}`.trim()}>
              <span aria-hidden="true">{prefix}</span>
              <span>{step}</span>
            </li>
          );
        })}
      </ol>
    </section>
  );
}
