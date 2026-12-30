import { useState } from "react";
import type { ApiClient } from "../api/client";
import type { CreateProject, ProjectSummary } from "../api/types";
import { useAction, useLoad } from "../lib/hooks";
import { cleanText } from "../lib/sanitize";
import { ErrorNote, Loading, Status } from "../components/ui";

export function ProjectList({ client, selected, onSelect }: { client: ApiClient; selected: string | null; onSelect: (id: string) => void }) {
  const list = useLoad(() => client.projects(), [client]);
  const [creating, setCreating] = useState(false);
  return (
    <nav aria-label="Projects">
      <div className="side-head"><h2>Projects</h2><button onClick={() => setCreating(true)} aria-label="New project">+ New</button></div>
      {list.loading && <Loading what="projects" />}
      <ErrorNote error={list.error} />
      {list.data && list.data.projects.length === 0 && <p className="muted" style={{ color: "var(--nav-muted)", padding: ".4rem" }}>No projects yet. Create your first one.</p>}
      <ul>
        {list.data?.projects.map((p: ProjectSummary) => (
          <li key={p.project_id}>
            <button className={`proj ${p.project_id === selected ? "on" : ""}`} aria-current={p.project_id === selected ? "page" : undefined} onClick={() => onSelect(p.project_id)}>
              <span className="proj-title">{cleanText(p.title)}</span>
              <span className="proj-meta"><Status value={p.status} /></span>
            </button>
          </li>
        ))}
      </ul>
      {creating && <NewProject client={client} onClose={() => setCreating(false)} onCreated={(id) => { setCreating(false); list.reload(); onSelect(id); }} />}
    </nav>
  );
}

const PRESETS = [
  { name: "Quick pilot", target: 5, daily: 3, note: "5 papers, 3 per day" },
  { name: "Standard", target: 10, daily: 5, note: "10 papers, 5 per day" },
  { name: "Deep review", target: 25, daily: 5, note: "25 papers, 5 per day" },
];
const STEPS = ["Question", "Sources & limits", "Review"];
const zones = () => {
  let local = "UTC";
  try { local = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC"; } catch { /* keep UTC */ }
  return Array.from(new Set(["UTC", local, "Asia/Jerusalem"]));
};

export function NewProject({ client, onClose, onCreated }: { client: ApiClient; onClose: () => void; onCreated: (id: string) => void }) {
  const [step, setStep] = useState(0);
  const [f, setF] = useState({ title: "", question: "", scope: "", target: 10, daily: 5, attempts: 3, rounds: 2, openalex: true, arxiv: false, preprints: true, criteria: "target papers reached", tz: "UTC" });
  const create = useAction((key: string, body: CreateProject) => client.createProject(body, key));
  const set = <K extends keyof typeof f>(k: K, v: (typeof f)[K]) => setF((cur) => ({ ...cur, [k]: v }));
  const sources = [f.openalex && "openalex", f.arxiv && "arxiv"].filter(Boolean) as string[];
  const ready0 = f.title.trim() && f.question.trim() && f.scope.trim();
  const ready1 = sources.length > 0 && f.target >= 1 && f.daily >= 1 && f.criteria.trim();
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (step < 2) { if (step === 0 ? ready0 : ready1) setStep(step + 1); return; }
    const out = await create.run({
      title: f.title.trim(),
      plan: {
        question: f.question.trim(), scope: f.scope.trim(), approved_sources: sources, allow_preprints: f.preprints, target_papers: f.target, daily_cap: f.daily,
        max_search_attempts: f.attempts, max_debate_rounds: f.rounds, budget_microusd: 0, timezone: f.tz, report_language: "en",
        stopping_criteria: f.criteria.split("\n").map((s) => s.trim()).filter(Boolean),
      },
    });
    if (out) onCreated(out.project_id);
  }
  return (
    <div className="modal" role="dialog" aria-modal="true" aria-label="New project">
      <form onSubmit={submit}>
        <h3>New research project</h3>
        <ol className="steps" aria-label="Progress">{STEPS.map((s, i) => <li key={s} className={i < step ? "done" : ""} aria-current={i === step ? "step" : undefined}>{i + 1}. {s}</li>)}</ol>
        {step === 0 && (<>
          <label>Title<input required autoFocus value={f.title} onChange={(e) => set("title", e.target.value)} placeholder="e.g. Multi-agent debate for reasoning" /></label>
          <label>Research question<textarea required value={f.question} onChange={(e) => set("question", e.target.value)} placeholder="What do you want to find out?" />
            <span className="hint">One clear question. It is used as the search query.</span></label>
          <label>Scope<textarea required value={f.scope} onChange={(e) => set("scope", e.target.value)} placeholder="What is in and out of scope?" /></label>
        </>)}
        {step === 1 && (<>
          <div className="presets" role="group" aria-label="Presets">{PRESETS.map((p) => (
            <button type="button" key={p.name} className={f.target === p.target && f.daily === p.daily ? "" : "ghost"} onClick={() => setF((c) => ({ ...c, target: p.target, daily: p.daily }))}>{p.name} · {p.note}</button>))}</div>
          <fieldset><legend>Free sources</legend>
            <label className="inline"><input type="checkbox" checked={f.openalex} onChange={(e) => set("openalex", e.target.checked)} /> OpenAlex</label>
            <label className="inline"><input type="checkbox" checked={f.arxiv} onChange={(e) => set("arxiv", e.target.checked)} /> arXiv</label>
            <label className="inline"><input type="checkbox" checked={f.preprints} onChange={(e) => set("preprints", e.target.checked)} /> allow preprints</label>
          </fieldset>
          <div className="grid4">
            <label>Target papers<input type="number" min={1} value={f.target} onChange={(e) => set("target", +e.target.value)} /></label>
            <label>Daily cap<input type="number" min={1} value={f.daily} onChange={(e) => set("daily", +e.target.value)} /></label>
            <label>Search attempts<input type="number" min={1} value={f.attempts} onChange={(e) => set("attempts", +e.target.value)} /></label>
            <label>Debate rounds<input type="number" min={0} value={f.rounds} onChange={(e) => set("rounds", +e.target.value)} /></label>
          </div>
          <label>Day boundary for the daily cap<select value={f.tz} onChange={(e) => set("tz", e.target.value)}>{zones().map((z) => <option key={z}>{z}</option>)}</select></label>
          <label>Stopping criteria (one per line)<textarea required value={f.criteria} onChange={(e) => set("criteria", e.target.value)} />
            <span className="hint">Only the numeric target is enforced by code; written criteria are shown for your review.</span></label>
        </>)}
        {step === 2 && (<>
          <dl className="kv" aria-label="Plan summary">
            <dt>Title</dt><dd>{cleanText(f.title)}</dd><dt>Question</dt><dd>{cleanText(f.question)}</dd><dt>Scope</dt><dd>{cleanText(f.scope)}</dd>
            <dt>Sources</dt><dd>{sources.join(", ")}{f.preprints ? " (preprints allowed)" : ""}</dd><dt>Target / daily cap</dt><dd>{f.target} papers / {f.daily} per day ({cleanText(f.tz)})</dd>
            <dt>Budget</dt><dd>$0 · local models only</dd>
          </dl>
          <div className="callout info">Creating the project does not start research. You approve the plan on the next screen, and only then can a run start.</div>
        </>)}
        <ErrorNote error={create.error} />
        <div className="row" style={{ justifyContent: "space-between" }}>
          <button type="button" className="ghost" onClick={step === 0 ? onClose : () => setStep(step - 1)}>{step === 0 ? "Cancel" : "Back"}</button>
          {step < 2
            ? <button disabled={!(step === 0 ? ready0 : ready1)}>Next</button>
            : <button disabled={create.busy}>{create.busy ? "Creating…" : "Create"}</button>}
        </div>
      </form>
    </div>
  );
}
