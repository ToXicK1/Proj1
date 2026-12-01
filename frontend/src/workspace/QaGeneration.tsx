import { useCallback, useEffect, useState } from "react";
import { ApiError } from "../api";
import { EmptyState, Skeleton, StatusPill, type Tone } from "../components/ui";
import { type GenerationDto, type GenerationMetrics, type GenerationsDto, qaApi } from "./qaApi";

// "Generate test cases from BRD" (your brief of 2026-12-01): QA asks the Test Case Generation agent to analyse an
// approved BRD version and draft cases; the agent asks the BA about unclear requirements instead of inventing
// behaviour; drafts land in the test library for QA to review. Nothing here approves anything.

const problem = (e: unknown) => (e instanceof ApiError ? e.message : "That did not work.");
const human = (s: string) => s.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
const STATUS: Record<GenerationDto["status"], [string, Tone]> = {
  pending: ["Waiting", "pending"], analysing: ["Analysing requirements", "pending"], generating: ["Designing cases", "pending"],
  completed: ["Completed", "success"], failed: ["Failed", "error"],
};
const TRIGGER: Record<GenerationDto["trigger"], string> = {
  ba_approval: "BA approved the requirements", on_demand: "Asked by QA", revision: "Revision of a case", impact: "New BRD version",
};
const CLARITY_TONE: Record<string, Tone> = { clear: "success", ambiguous: "warning", incomplete: "warning", contradictory: "error" };
const pct = (v: number | null) => (v == null ? "—" : `${v}%`);

export function GenerationMetricsRow({ m }: { m: GenerationMetrics }) {
  return (
    <div className="qw-tiles qw-tiles-small" aria-label="AI test design quality">
      <div className="qw-tile"><span className="qw-tile-label">Reviewer acceptance</span><strong className="qw-tile-value">{pct(m.acceptance_rate)}</strong>
        <span className="small muted">{m.approved} approved · {m.reviewed} edited · {m.rejected} rejected · {m.ai_draft} waiting</span></div>
      <div className="qw-tile"><span className="qw-tile-label">Requirement coverage</span><strong className="qw-tile-value">{pct(m.requirement_coverage)}</strong>
        <span className="small muted">of analysed requirements got cases</span></div>
      <div className="qw-tile"><span className="qw-tile-label">Completeness</span><strong className="qw-tile-value">{pct(m.completeness)}</strong>
        <span className="small muted">drafts runnable without guessing</span></div>
      <div className="qw-tile"><span className="qw-tile-label">Duplicate rate</span><strong className="qw-tile-value">{pct(m.duplicate_rate)}</strong>
        <span className="small muted">dropped as repeats</span></div>
      <div className="qw-tile"><span className="qw-tile-label">Traceability</span><strong className="qw-tile-value">{pct(m.traceability)}</strong>
        <span className="small muted">drafts linked to their source requirement</span></div>
    </div>
  );
}

function GenerationDetail({ projectId, id }: { projectId: string; id: string }) {
  const [g, setG] = useState<GenerationDto | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let stop = false;
    const tick = () => qaApi.generation(projectId, id).then((r) => {
      if (stop) return;
      setG(r);
      if (["pending", "analysing", "generating"].includes(r.status)) window.setTimeout(tick, 3000);
    }).catch((e) => setError(problem(e)));
    void tick();
    return () => { stop = true; };
  }, [projectId, id]);
  if (error) return <p role="alert" className="error">{error}</p>;
  if (!g) return <Skeleton />;
  const r = g.report ?? {};
  return (
    <section className="stack-sm qa-gen" aria-label={`Generation ${g.number}`}>
      <header className="row-between">
        <h4>Generation {g.number} · {TRIGGER[g.trigger]}{g.params.package ? ` · BRD version ${g.params.package}` : ""}</h4>
        <StatusPill label={STATUS[g.status][0]} tone={STATUS[g.status][1]} />
      </header>
      <p className="small muted">Agent {g.agent || "qa-test-designer"} · {g.runs} recorded model call(s)
        {g.params.categories ? ` · categories: ${g.params.categories.map(human).join(", ")}` : ""}
        {g.params.requirements?.length ? ` · requirements: ${g.params.requirements.join(", ")}` : " · all requirements"}
        {g.params.case ? ` · revising ${g.params.case}: “${g.params.comment}”` : ""}</p>
      {g.failure && <p role="alert" className="error small">{g.failure}</p>}
      {r.impact && (
        <div aria-label="Impact of the new BRD version">
          <h4>Impact of BRD version {r.package} against version {g.params.from_package}</h4>
          <ul className="list small">
            <li><strong>New:</strong> {r.impact.new.map((x) => x.key).join(", ") || "none"}</li>
            <li><strong>Modified:</strong> {r.impact.modified.map((x) => `${x.key} (v${x.from_version}→v${x.to_version}: ${x.changed.map(human).join(", ")})`).join("; ") || "none"}</li>
            <li><strong>Removed:</strong> {r.impact.removed.map((x) => x.key).join(", ") || "none"}</li>
            <li><strong>Test cases to re-check:</strong> {r.impact.affected_cases.map((x) => `${x.case} (${x.reason}, ${x.requirement})`).join("; ") || "none"}.
              Nothing approved was changed or deleted; QA decides.</li>
          </ul>
        </div>
      )}
      {(g.analysis?.length ?? 0) > 0 && (
        <table className="table small" aria-label="Requirement analysis">
          <thead><tr><th>Requirement</th><th>Clarity</th><th>Issues</th><th>Question to the BA</th></tr></thead>
          <tbody>
            {g.analysis!.map((a) => (
              <tr key={a.requirement}>
                <td><strong>{a.requirement}</strong>{!a.testable && <span className="muted"> (not testable as written)</span>}</td>
                <td><StatusPill label={human(a.clarity)} tone={CLARITY_TONE[a.clarity]} />{a.not_analysed && <span className="muted"> not analysed</span>}</td>
                <td>{a.issues.join("; ")}{a.dependencies.length > 0 && <span className="muted"> · depends on {a.dependencies.join(", ")}</span>}</td>
                <td>{a.questions.join(" ")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {g.status === "completed" && (
        <ul className="list small" aria-label="Generation report">
          <li><strong>Drafted:</strong> {r.drafted?.length ?? 0} case(s){r.drafted?.length ? `: ${r.drafted.map((d) => `${d.key} (${d.requirement}${d.scenario ? `, ${d.scenario}` : ""})`).join(", ")}` : ""}</li>
          <li><strong>Held for the BA's answer:</strong> {r.held_for_clarification?.join(", ") || "none"}{r.questions_posted ? ` · ${r.questions_posted} question(s) posted on the requirements` : ""}</li>
          <li><strong>Dropped:</strong> {Object.entries(r.dropped ?? {}).filter(([, n]) => n).map(([k, n]) => `${n} ${human(k).toLowerCase()}`).join(", ") || "none"}</li>
          {(r.duplicates?.length ?? 0) > 0 && <li><strong>Duplicates:</strong> {r.duplicates!.map((d) => `“${d.title}” repeats ${d.duplicate_of}`).join("; ")}</li>}
          <li><strong>Coverage gaps:</strong> {r.gaps?.join(", ") || "none"}{(r.under_covered?.length ?? 0) > 0 && ` · fewer cases than acceptance criteria: ${r.under_covered!.join(", ")}`}</li>
        </ul>
      )}
      {g.metrics && g.status === "completed" && <GenerationMetricsRow m={g.metrics} />}
    </section>
  );
}

export function GeneratePanel({ projectId, onChange }: { projectId: string; onChange: () => void }) {
  const [data, setData] = useState<GenerationsDto | null>(null);
  const [packageId, setPackageId] = useState("");
  const [chosen, setChosen] = useState<string[]>([]);
  const [categories, setCategories] = useState<string[]>([]);
  const [open, setOpen] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => {
    qaApi.generations(projectId).then((d) => {
      setData(d);
      setCategories((c) => (c.length ? c : d.categories));
      setPackageId((p) => p || d.packages[0]?.id || "");
    }).catch((e) => setError(problem(e)));
  }, [projectId]);
  useEffect(load, [load]);
  const busy = data?.items.some((g) => ["pending", "analysing", "generating"].includes(g.status));
  useEffect(() => {
    if (!busy) return undefined;
    const t = window.setInterval(() => { load(); onChange(); }, 4000);
    return () => window.clearInterval(t);
  }, [busy, load, onChange]);
  if (error && !data) return <p role="alert" className="error">{error}</p>;
  if (!data) return <Skeleton />;
  const pkg = data.packages.find((p) => p.id === packageId);
  const start = async () => {
    setError(null);
    try {
      const g = await qaApi.generate(projectId, { package_id: packageId || undefined, requirement_ids: chosen, categories });
      setOpen(g.id); load();
    } catch (e) { setError(problem(e)); }
  };
  return (
    <div className="stack-sm" aria-label="Generate test cases from BRD">
      {data.packages.length === 0 ? (
        <EmptyState title="No approved BRD yet.">When the Business Analyst approves the requirements, they reach QA here and the AI drafts test cases from them.</EmptyState>
      ) : data.can_generate && (
        <form className="stack-sm qa-start" aria-label="Start a generation" onSubmit={(e) => { e.preventDefault(); void start(); }}>
          <label>Approved BRD version
            <select aria-label="Approved BRD version" value={packageId} onChange={(e) => { setPackageId(e.target.value); setChosen([]); }}>
              {data.packages.map((p) => <option key={p.id} value={p.id}>Version {p.number}: {p.title} ({p.requirements.length} requirement(s))</option>)}
            </select>
          </label>
          {pkg && (
            <fieldset><legend>Requirements <span className="muted small">(none chosen: all of them)</span></legend>
              <div className="qw-checks">
                {pkg.requirements.map((r) => (
                  <label key={r.id} className="check"><input type="checkbox" checked={chosen.includes(r.id)}
                    onChange={(e) => setChosen((x) => (e.target.checked ? [...x, r.id] : x.filter((y) => y !== r.id)))} />{r.key} {r.title}</label>
                ))}
              </div>
            </fieldset>
          )}
          <fieldset><legend>Scenario categories</legend>
            <div className="qw-checks">
              {data.categories.map((c) => (
                <label key={c} className="check"><input type="checkbox" checked={categories.includes(c)}
                  onChange={(e) => setCategories((x) => (e.target.checked ? [...x, c] : x.filter((y) => y !== c)))} />{human(c)}</label>
              ))}
            </div>
          </fieldset>
          <p className="muted small">The agent first checks each requirement; it asks the Business Analyst about anything unclear (as a comment on the
            requirement) and designs cases only for the clear ones. Drafts arrive in the library as AI drafts for you to review.</p>
          <span className="actions"><button type="submit" disabled={categories.length === 0 || busy}>{busy ? "A generation is running…" : "Generate test cases"}</button></span>
        </form>
      )}
      {error && <p role="alert" className="error small">{error}</p>}
      {data.items.length > 0 && <GenerationMetricsRow m={data.metrics} />}
      <ul className="list" aria-label="Generations">
        {data.items.map((g) => (
          <li key={g.id}>
            <button type="button" className={`link-button${open === g.id ? " active" : ""}`} onClick={() => setOpen(open === g.id ? null : g.id)}>
              Generation {g.number}: {TRIGGER[g.trigger]}</button>{" "}
            <StatusPill label={STATUS[g.status][0]} tone={STATUS[g.status][1]} />{" "}
            <span className="small muted">{g.summary.drafted} drafted · {g.summary.held} held · {g.summary.questions} question(s) to the BA · {g.requested_by}</span>
            {open === g.id && <GenerationDetail projectId={projectId} id={g.id} />}
          </li>
        ))}
      </ul>
    </div>
  );
}
