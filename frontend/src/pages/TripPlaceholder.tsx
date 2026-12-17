import { Link, useParams } from "react-router-dom";

export function TripPlaceholder() {
  const { groupId = "" } = useParams();
  return (
    <section className="card stack-md">
      <h1>Live trip monitor</h1>
      <p className="muted" style={{ margin: 0 }}>
        Group <code>{groupId}</code> live tracking &amp; Plan B dashboard (coming in V5).
      </p>
      <div className="row-wrap">
        <Link to={`/g/${groupId}`} className="btn btn-secondary">
          Back to group home
        </Link>
      </div>
    </section>
  );
}
