import { useState } from "react";
import type { ApiClient } from "../api/client";
import type { RoutingAssignment, RoutingProposal, RoutingVersion } from "../api/types";
import { useAction, useLoad } from "../lib/hooks";
import { cleanText, microUsd, show } from "../lib/sanitize";
import { Disclosures, Empty, ErrorNote, Kpi, Loading, Progress, Status, Time } from "../components/ui";

const PROVIDER_CHOICES = ["ollama", "anthropic"] as const;
const modeOf = (a: Record<string, RoutingAssignment>): RoutingProposal["mode"] => {
  const paid = Object.values(a).map((x) => x.provider !== "ollama");
  return paid.every(Boolean) ? "cloud" : paid.some(Boolean) ? "hybrid" : "local";
};

function Assignments({ rows }: { rows: Record<string, RoutingAssignment> }) {
  return (
    <div className="tablewrap"><table><thead><tr><th>Agent</th><th>Provider</th><th>Model</th><th>Price in / out (µUSD per 1M tokens)</th><th>Max output tokens</th></tr></thead>
      <tbody>{Object.entries(rows).map(([agent, a]) => (
        <tr key={agent}><td>{cleanText(agent)}</td><td>{cleanText(a.provider)}{a.provider === "ollama" ? " (local, $0)" : " (paid)"}</td><td>{cleanText(a.model_id)}</td>
          <td>{a.provider === "ollama" ? "free" : `${a.price_in_microusd_per_mtok} / ${a.price_out_microusd_per_mtok}`}</td><td>{a.max_output_tokens}</td></tr>))}</tbody></table></div>
  );
}

function KeyForm({ client, name, onDone }: { client: ApiClient; name: string; onDone: () => void }) {
  const [value, setValue] = useState("");
  const save = useAction((_k: string, v: string) => client.setProviderKey(name, v));
  const remove = useAction((_k: string) => client.deleteProviderKey(name));
  return (
    <form className="row" onSubmit={async (e) => { e.preventDefault(); const v = value; if ((await save.run(v)) !== undefined) { setValue(""); onDone(); } }}>
      <input type="password" autoComplete="off" spellCheck={false} aria-label={`${name} API key`} placeholder="paste API key (stored on the backend, never shown again)" value={value} onChange={(e) => setValue(e.target.value)} />
      <button disabled={save.busy || value.length < 16}>Save key</button>
      <button type="button" className="danger" disabled={remove.busy} onClick={async () => { if ((await remove.run()) !== undefined) onDone(); }}>Remove key</button>
      <ErrorNote error={save.error} /><ErrorNote error={remove.error} />
    </form>
  );
}

function Proposal({ client, projectId, base, onDone }: { client: ApiClient; projectId: string; base: Record<string, RoutingAssignment>; onDone: () => void }) {
  const [rows, setRows] = useState<Record<string, RoutingAssignment>>(base);
  const propose = useAction((key: string, body: RoutingProposal) => client.proposeRouting(projectId, body, key));
  const set = (agent: string, patch: Partial<RoutingAssignment>) => setRows((r) => ({ ...r, [agent]: { ...r[agent], ...patch } }));
  const num = (v: string) => Math.max(0, Math.floor(Number(v) || 0));
  return (
    <form onSubmit={async (e) => { e.preventDefault(); if (await propose.run({ mode: modeOf(rows), assignments: rows })) onDone(); }} aria-label="Propose routing">
      <h4>Propose a routing</h4>
      <p className="muted">A proposal changes nothing until you approve it. Resulting mode: <strong>{modeOf(rows)}</strong>. Prices are what you enter; none are looked up.</p>
      {Object.entries(rows).map(([agent, a]) => (
        <fieldset key={agent} className="row"><legend>{cleanText(agent)}</legend>
          <label>Provider <select aria-label={`${agent} provider`} value={a.provider} onChange={(e) => set(agent, e.target.value === "ollama"
            ? { provider: "ollama", price_in_microusd_per_mtok: 0, price_out_microusd_per_mtok: 0 } : { provider: e.target.value })}>
            {PROVIDER_CHOICES.map((p) => <option key={p} value={p}>{p}{p === "ollama" ? " (local)" : " (paid)"}</option>)}</select></label>
          <label>Model <input aria-label={`${agent} model`} value={a.model_id} onChange={(e) => set(agent, { model_id: e.target.value })} /></label>
          {a.provider !== "ollama" && (<>
            <label>Price in <input type="number" min={0} aria-label={`${agent} price in`} value={a.price_in_microusd_per_mtok} onChange={(e) => set(agent, { price_in_microusd_per_mtok: num(e.target.value) })} /></label>
            <label>Price out <input type="number" min={0} aria-label={`${agent} price out`} value={a.price_out_microusd_per_mtok} onChange={(e) => set(agent, { price_out_microusd_per_mtok: num(e.target.value) })} /></label>
          </>)}
          <label>Max output <input type="number" min={256} aria-label={`${agent} max output`} value={a.max_output_tokens} onChange={(e) => set(agent, { max_output_tokens: num(e.target.value) })} /></label>
        </fieldset>))}
      <button disabled={propose.busy}>Propose routing</button>
      <ErrorNote error={propose.error} />
    </form>
  );
}

function VersionCard({ client, projectId, v, budget, onDone }: { client: ApiClient; projectId: string; v: RoutingVersion; budget: number | null; onDone: () => void }) {
  const [paidOk, setPaidOk] = useState(false);
  const [typed, setTyped] = useState("");
  const decide = useAction((key: string, body: { approve: boolean; confirm_paid?: boolean; confirm_budget_microusd?: number }) => client.decideRouting(projectId, v.version, body, key));
  const ready = !v.paid || (paidOk && budget !== null && budget > 0 && typed.trim() === String(budget));
  async function act(approve: boolean) {
    const out = await decide.run(approve ? (v.paid ? { approve, confirm_paid: true, confirm_budget_microusd: Number(typed) } : { approve }) : { approve });
    if (out) onDone();
  }
  return (
    <article className="card" aria-label={`Routing version ${v.version}`}>
      <header className="row"><h4>Version {v.version} · {cleanText(v.mode)}</h4><Status value={v.status} />{v.paid && <span className="badge warn">uses a paid provider</span>}</header>
      <Assignments rows={v.assignments as Record<string, RoutingAssignment>} />
      <p className="muted">Proposed by {cleanText(v.proposed_by)} at <Time value={v.created_at} />
        {v.decided_by ? <> · decided by {cleanText(v.decided_by)} at <Time value={v.decided_at} /></> : null}
        {v.paid && v.approved_budget_microusd != null ? ` · approved for plan v${v.approved_plan_version} with budget ${microUsd(v.approved_budget_microusd)}` : ""}</p>
      {v.status === "proposed" && (
        <div>
          {v.paid && (
            <fieldset><legend>Paid use needs your explicit approval</legend>
              <label><input type="checkbox" checked={paidOk} onChange={(e) => setPaidOk(e.target.checked)} /> I approve paid provider calls for the agents above.</label>
              <label>Type the plan budget to confirm it ({budget === null ? "no approved plan" : `${budget} micro-USD = ${microUsd(budget)}`}):{" "}
                <input aria-label="Confirm budget" inputMode="numeric" value={typed} onChange={(e) => setTyped(e.target.value)} /></label>
            </fieldset>)}
          <div className="row">
            <button disabled={decide.busy || !ready} onClick={() => act(true)}>Approve</button>
            <button className="danger" disabled={decide.busy} onClick={() => act(false)}>Reject</button>
          </div>
          <ErrorNote error={decide.error} />
        </div>)}
    </article>
  );
}

export function ModelsTab({ client, projectId, onChanged }: { client: ApiClient; projectId: string; onChanged: () => void }) {
  const state = useLoad(() => client.routing(projectId), [client, projectId]);
  const metrics = useLoad(() => client.metrics(projectId), [client, projectId]);
  const u = metrics.data?.usage;
  const d = state.data;
  const done = () => { state.reload(); onChanged(); };
  return (
    <div>
      {state.loading && <Loading what="model routing" />}
      <ErrorNote error={state.error} />
      {d && (<>
        <section className="grid" aria-label="Usage and budget">
          <Kpi label="Budget" value={d.plan_budget_microusd === null ? "—" : d.plan_budget_microusd === 0 ? "$0" : microUsd(d.plan_budget_microusd)}
            sub={d.plan_budget_microusd === 0 ? "local models only: nothing can be spent" : d.plan_budget_microusd ? "approved ceiling for this plan" : "no approved plan"}>
            <Progress value={u?.actual_microusd} max={d.plan_budget_microusd} label="Budget used" tone="warn" /></Kpi>
          <Kpi label="Spent" value={u ? microUsd(u.actual_microusd) : metrics.loading ? "…" : "—"} sub={u ? `${u.provider_calls} model call(s)` : undefined} />
          <Kpi label="Tokens in / out" value={u ? `${u.input_tokens.toLocaleString()} / ${u.output_tokens.toLocaleString()}` : metrics.loading ? "…" : "—"} sub={u?.models.length ? u.models.map(cleanText).join(", ") : undefined} />
        </section>
        <section aria-label="Effective routing">
          <h3>Models in use: <span data-testid="effective-mode">{cleanText(d.effective)}</span>{d.is_default ? " (default: local Ollama, $0)" : ""}</h3>
          {d.active ? <Assignments rows={d.active.assignments as Record<string, RoutingAssignment>} /> : <Assignments rows={d.default_assignments as Record<string, RoutingAssignment>} />}
          {d.approval_current === false && (
            <div className="callout warn" role="alert" data-testid="routing-stale">The paid-routing approval no longer matches the active plan version or budget. Runs are refused until you approve a routing again.</div>)}
        </section>
        <section aria-label="Providers">
          <h3>Providers</h3>
          <div className="tablewrap"><table><thead><tr><th>Provider</th><th>Kind</th><th>API key</th></tr></thead>
            <tbody>{d.providers.map((p) => (
              <tr key={p.name}><td>{cleanText(p.name)}</td><td>{p.kind === "local" ? "local, $0" : "paid"}</td>
                <td>{p.kind === "local" ? "not needed" : p.configured ? `stored (${cleanText(show(p.key_source))})` : "not configured"}</td></tr>))}</tbody></table></div>
          {d.providers.filter((p) => p.kind === "paid").map((p) => d.can_manage_keys
            ? <div key={p.name}><h4>{cleanText(p.name)} key</h4><KeyForm client={client} name={p.name} onDone={done} /></div>
            : <p key={p.name} className="muted">Keys are managed by a backend administrator.</p>)}
        </section>
        <section aria-label="Routing versions">
          <h3>Routing versions</h3>
          {d.versions.length === 0 && <Empty>No routing has been proposed; every agent uses the local default.</Empty>}
          {[...d.versions].reverse().map((v) => <VersionCard key={v.version} client={client} projectId={projectId} v={v} budget={d.plan_budget_microusd} onDone={done} />)}
          <Proposal client={client} projectId={projectId} base={d.active ? (d.active.assignments as Record<string, RoutingAssignment>) : (d.default_assignments as Record<string, RoutingAssignment>)} onDone={done} />
        </section>
        <Disclosures items={d.disclosures} />
      </>)}
    </div>
  );
}
