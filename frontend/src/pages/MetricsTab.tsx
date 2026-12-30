import type { ApiClient } from "../api/client";
import type { Evaluation } from "../api/types";
import { useLoad } from "../lib/hooks";
import { cleanText, microUsd, show } from "../lib/sanitize";
import { Counts, Disclosures, ErrorNote, Loading } from "../components/ui";

/** Origin of an evaluation, so a real local run is never presented as a synthetic fixture (or the other way round). */
export function EvaluationView({ ev }: { ev: Evaluation }) {
  const live = ev.display_mode === "live";
  return (
    <div className="card" aria-label="Latest evaluation">
      <h4>
        <span className={`badge ${live ? "badge-live" : "badge-fixture"}`} data-testid="eval-origin">{live ? "LIVE LOCAL RUN" : ev.display_mode === "fixture" ? "SYNTHETIC FIXTURE" : cleanText(ev.display_mode).toUpperCase()}</span>{" "}
        <span className="muted">recorded mode: {cleanText(ev.mode)} · models: {ev.models.length ? ev.models.map(cleanText).join(", ") : "none recorded"}</span>
      </h4>
      {ev.note && <div className="callout warn" data-testid="eval-note">{cleanText(ev.note)}</div>}
      <div className="tablewrap"><table>
        <thead><tr><th>Metric</th><th>Value</th><th>Unit</th><th>Sample</th><th>Limitation</th></tr></thead>
        <tbody>{ev.metrics.map((m) => <tr key={m.name}><td>{cleanText(m.name)}</td><td>{m.value === null ? "—" : m.value}</td><td>{cleanText(m.unit)}</td><td>{m.sample_size}</td><td>{show(m.limitation)}</td></tr>)}</tbody>
      </table></div>
      <ul>{ev.limitations.map((l, i) => <li key={i} className="muted">{cleanText(l)}</li>)}</ul>
    </div>
  );
}

export function MetricsTab({ client, projectId }: { client: ApiClient; projectId: string }) {
  const m = useLoad(() => client.metrics(projectId), [client, projectId]);
  const d = m.data;
  return (
    <div>
      {m.loading && <Loading what="metrics" />}
      <ErrorNote error={m.error} />
      {d && (
        <>
          <Disclosures items={d.disclosures} />
          <p className="muted">Operational counts straight from the server. Nothing here is a quality or accuracy score.</p>
          <div className="agents">
            <div className="card small"><h4>Runs</h4><Counts data={d.runs} /></div>
            <div className="card small"><h4>Tasks</h4><Counts data={d.tasks} /></div>
            <div className="card small"><h4>Decisions</h4><Counts data={d.decisions} empty="no debate decisions" /></div>
            <div className="card small"><h4>Coverage</h4><Counts data={(d.coverage as Record<string, Record<string, number>>).papers} /><Counts data={(d.coverage as Record<string, Record<string, number>>).claims} /></div>
          </div>
          <h4>Usage</h4>
          <dl className="kv">
            <dt>Model(s) used</dt><dd>{d.usage.models.length ? d.usage.models.map(cleanText).join(", ") : "none"}</dd>
            <dt>Provider calls</dt><dd>{d.usage.provider_calls}</dd>
            <dt>Input / output tokens</dt><dd>{d.usage.input_tokens} / {d.usage.output_tokens}</dd>
            <dt>Median latency</dt><dd>{d.usage.provider_calls ? `${d.usage.median_latency_ms} ms` : "—"}</dd>
            <dt>Actual cost</dt><dd>{microUsd(d.usage.actual_microusd)}</dd>
          </dl>
          <h4>Claim relations (current)</h4>
          <Counts data={d.relations.current_by_type} empty="no relations" />
          <p className="muted">Superseded after re-verification: {d.relations.stale}</p>
          <h4>Review</h4>
          <dl className="kv"><dt>Critiques</dt><dd>{d.critiques}</dd><dt>Pending optimization proposals</dt><dd>{d.pending_optimization_proposals}</dd></dl>
          <h4>Latest evaluation</h4>
          {d.latest_evaluation ? <EvaluationView ev={d.latest_evaluation} /> : <p className="muted">none recorded</p>}
        </>
      )}
    </div>
  );
}
