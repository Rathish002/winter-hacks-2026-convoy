import { Link } from "react-router-dom";

export function Landing() {
  return (
    <div className="stack-lg">
      <section className="card stack-md">
        <h1>Plan a group trip to Goa that survives winter fog</h1>
        <p className="muted" style={{ margin: 0, fontSize: "1rem" }}>
          Friends flying, training, or bussing in from six cities? Converge lines up everyone&apos;s
          arrivals under live winter fog risk, finds fair compromises when budgets or schedules clash,
          and watches your journeys so nobody gets stranded alone.
        </p>
        <div className="row-wrap">
          <Link to="/new" className="btn btn-primary">
            Plan a trip
          </Link>
        </div>
      </section>

      <section className="grid-2">
        <div className="card stack-sm">
          <h2>1. Collect constraints</h2>
          <p className="muted" style={{ margin: 0 }}>
            Share one invite link. Everyone sets their origin city, budget, transport modes, and
            flexibility in under a minute.
          </p>
        </div>
        <div className="card stack-sm">
          <h2>2. Converge &amp; monitor</h2>
          <p className="muted" style={{ margin: 0 }}>
            Compare plans scored against live fog forecasts, vote to lock, and get calm Plan B alerts
            if winter delays a train or flight.
          </p>
        </div>
      </section>
    </div>
  );
}
