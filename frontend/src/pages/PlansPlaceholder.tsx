import { Link, useParams } from "react-router-dom";

export function PlansPlaceholder() {
  const { groupId = "" } = useParams();
  return (
    <section className="card stack-md">
      <h1>Plans &amp; voting</h1>
      <p className="muted" style={{ margin: 0 }}>
        Group <code>{groupId}</code> is ready for the plans &amp; voting screen (coming in V4).
      </p>
      <div className="row-wrap">
        <Link to={`/g/${groupId}`} className="btn btn-secondary">
          Back to group home
        </Link>
      </div>
    </section>
  );
}
