import { useEffect, useState } from "react";
import type { ApiClient } from "../api/client";
import type { RunStatus, Stopping } from "../api/types";
import { useAction, useLoad, usePoll } from "../lib/hooks";
import { cleanText, microUsd, show } from "../lib/sanitize";
import { Counts, Empty, ErrorNote, Loading, Status, Time } from "../components/ui";
import { Pipeline, StatusStack } from "../components/pipeline";
import { AgentIcon, agentDef } from "../components/agents";
import { Timeline } from "../components/lab";
import { useCaps } from "../lib/caps";

const ACTIVE = new Set(["pending", "queued", "running"]);

export function RunsTab({ client, projectId, onChanged, stopping }: { client: ApiClient; projectId: string; onChanged: () => void; stopping?: Stopping | null }) {
  const runs = useLoad(() => client.runs(projectId), [client, projectId]);
  const activity = useLoad(() => client.activity(projectId), [client, projectId]);
  const elig = useLoad(() => client.eligibility(projectId), [client, projectId]);  // read-only: would the daily scheduled run do real work now?
  const [watch, setWatch] = useState<string | null>(null);
  const [live, setLive] = useState<RunStatus | null>(null);
  const [finished, setFinished] = useState<RunStatus | null>(null);
  const start = useAction((key: string) => client.startRun(projectId, key));
  const caps = useCaps();

  const poll = usePoll(async () => {
    if (!watch) return true;
    const s = await client.run(projectId, watch);
    setLive(s);
    if (!ACTIVE.has(s.status)) { runs.reload(); activity.reload(); onChanged(); setFinished(s); setWatch(null); return true; }
    return false;
  }, watch !== null);

  const latestActive = runs.data?.runs.find((r) => ACTIVE.has(r.status));
  useEffect(() => { if (latestActive && watch === null) setWatch(latestActive.run_id); }, [latestActive, watch]);

  async function go() {
    const out = await start.run();
    if (out) { setFinished(null); setWatch(out.run_id); runs.reload(); }
  }
  return (
    <div>
      {caps.research ? (
        <div className="row">
          <button onClick={go} disabled={start.busy || watch !== null || stopping?.runs_needed === false}>{start.busy ? "Starting…" : "Start run"}</button>
          <span className="muted">Needs an approved plan. Runs use local models and free sources only.</span>
        </div>
      ) : (
        <div className="callout info" role="note" data-testid="research-off">
          <strong>Live research is switched off on this public demo.</strong> The server refuses to start runs, so no model is called and nothing is spent.
          Run ResearchMind on your own machine (local models, free sources) to research for real; this tab then shows live runs.
        </div>
      )}
      {stopping?.runs_needed === false && (
        <div className="callout info" role="status" data-testid="stopping-met">
          <strong>{stopping.blocked_by ? "A new run is blocked." : "No further run is needed."}</strong> {cleanText(stopping.reason)}
        </div>
      )}
      {elig.data && caps.research && (
        <p className="muted" data-testid="schedule-eligibility">
          Daily scheduled run (07:00 Asia/Jerusalem, only if an n8n workflow is enabled): {elig.data.eligible
            ? `eligible${elig.data.would_resume ? " (would resume an interrupted run)" : ""}`
            : `not eligible: ${cleanText(elig.data.reason)}`}{elig.data.local_default ? " · local inference, $0" : " · approved paid routing"}
        </p>
      )}
      <ErrorNote error={start.error} />
      {poll.rateLimitedFor !== null && <div className="callout warn" role="status">Rate limited: pausing status updates for {poll.rateLimitedFor}s.</div>}
      {live && watch && (
        <article className="card" aria-label="Live run"><h3>Run in progress <Status value={live.status} /></h3><Counts data={live.tasks as Record<string, number>} /></article>
      )}
      {finished && !watch && (
        <article className="card" aria-label="Last run"><h3>Run finished <Status value={finished.status} /></h3><Counts data={finished.tasks as Record<string, number>} /></article>
      )}

      <h3>Runs</h3>
      {runs.loading && <Loading what="runs" />}
      <ErrorNote error={runs.error} />
      {runs.data && runs.data.runs.length === 0 && <Empty>No runs yet.</Empty>}
      {runs.data && runs.data.runs.length > 0 && (
        <div className="tablewrap"><table><thead><tr><th>Run</th><th>Plan v</th><th>Status</th><th>Trigger</th><th>Started</th><th>Completed</th></tr></thead>
          <tbody>{runs.data.runs.map((r) => (
            <tr key={r.run_id}><td><code>{cleanText(r.run_id).slice(0, 8)}</code></td><td>{r.plan_version}</td><td><Status value={r.status} /></td>
              <td>{show(r.trigger_kind)}</td><td><Time value={r.triggered_at} /></td><td><Time value={r.completed_at} /></td></tr>))}</tbody></table></div>
      )}

      <h3>Pipeline</h3>
      {activity.data ? <Pipeline byAgent={activity.data.by_agent} /> : null}
      <h3>Agent activity</h3>
      {activity.loading && <Loading what="activity" />}
      <ErrorNote error={activity.error} />
      {activity.data && Object.keys(activity.data.by_agent).length === 0 && <Empty>No agent tasks have run yet.</Empty>}
      {activity.data && Object.keys(activity.data.by_agent).length > 0 && (
        <>
          <div className="agents">{Object.entries(activity.data.by_agent).map(([agent, counts]) => (
            <div className="card small" key={agent} style={{ ["--agent" as string]: agentDef(agent).color }}><h4><AgentIcon id={agent} tile /> {cleanText(agent)}</h4><StatusStack counts={counts as Record<string, number>} /><Counts data={counts as Record<string, number>} /></div>))}</div>
          <h3>Task timeline</h3><Timeline tasks={activity.data.tasks} />
          <details><summary>Task table</summary>
          <div className="tablewrap"><table><thead><tr><th>Agent</th><th>Task</th><th>Status</th><th>Retries</th><th>Model</th><th>Tokens in/out</th><th>Latency</th><th>Cost</th></tr></thead>
            <tbody>{activity.data.tasks.map((t) => (
              <tr key={t.task_id}><td>{cleanText(t.agent)}</td><td>{cleanText(t.task_type)}</td><td><Status value={t.status} /></td><td>{t.retry_count}/{t.max_retries}</td>
                <td>{t.model_call ? show(t.model_id) : <span className="muted">code only (no model)</span>}</td><td>{show(t.input_tokens)} / {show(t.output_tokens)}</td><td>{t.latency_ms === null ? "—" : `${t.latency_ms} ms`}</td>
                <td>{microUsd(t.actual_microusd)}{t.usage_state && t.usage_state !== "settled" ? ` (${cleanText(t.usage_state)})` : ""}</td></tr>))}</tbody></table></div></details>
          {activity.data.truncated && <p className="muted">Showing the most recent tasks only.</p>}
        </>
      )}
    </div>
  );
}
