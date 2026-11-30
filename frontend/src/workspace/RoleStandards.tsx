import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ApiError } from "../api";
import { EmptyState, Skeleton, StatusPill } from "../components/ui";
import { type StandardsOverviewDto, standardsApi } from "./standardsApi";

/** A role's project standards inside its overview: the approved rules its AI steps follow (its own, then the ones for
 * every step), and the way to the documents. */
export function RoleStandards({ projectId, department }: { projectId: string; department: string }) {
  const [data, setData] = useState<StandardsOverviewDto | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    standardsApi.overview(projectId).then(setData).catch((e) => setError(e instanceof ApiError ? e.message : "Could not load the standards."));
  }, [projectId]);
  if (error) return <p role="alert" className="error">{error}</p>;
  if (!data) return <Skeleton />;
  const mine = data.areas.filter((a) => a.area === department || a.area === "general");
  return (
    <div className="stack">
      <p className="muted">The project's standards, given by the administrator. The AI follows these rules on every step of this
        role; you can read the full documents on the <Link to={`/projects/${encodeURIComponent(projectId)}/standards`}>standards page</Link>.</p>
      {mine.every((a) => !a.approved) && <EmptyState title="No approved standards yet.">They appear here once the administrator approves them.</EmptyState>}
      {mine.filter((a) => a.approved).map((a) => (
        <section key={a.area} aria-label={`Standards: ${a.label}`}>
          <h3>{a.label} <span className="muted small">version {a.approved!.version} · {a.approved!.filename}</span></h3>
          <ol className="standards-approved">
            {a.approved!.rules.map((x, i) => <li key={i}><StatusPill label={x.kind === "mandatory" ? "Mandatory" : "Recommended"}
              tone={x.kind === "mandatory" ? "info" : "neutral"} /> <strong>{x.title}</strong>: {x.rule}</li>)}
          </ol>
        </section>
      ))}
    </div>
  );
}
