import type { PlanSet } from "@contracts/types";

interface ExplanationCardProps {
  planSet: PlanSet;
}

export function ExplanationCard({ planSet }: ExplanationCardProps) {
  const isLiveWeather = planSet.weatherConfidence === "live";

  return (
    <section className="card stack-sm">
      <div className="row-between">
        <div className="row-wrap">
          <span className="pill pill-ice">AI summary</span>
          {planSet.explanationFallback ? (
            <span className="pill pill-amber">auto-generated</span>
          ) : null}
        </div>
        {planSet.weatherConfidence ? (
          <span className={`pill ${isLiveWeather ? "pill-green" : "pill-amber"}`}>
            {isLiveWeather ? "Live fog forecast" : "Historical fog baseline"}
          </span>
        ) : null}
      </div>

      <p style={{ margin: 0 }}>
        {planSet.explanation ?? "Plans are ready for the group to review and vote on."}
      </p>
    </section>
  );
}
