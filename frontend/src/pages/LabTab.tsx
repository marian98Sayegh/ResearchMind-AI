import { useState } from "react";
import type { ApiClient } from "../api/client";
import type { Activity } from "../api/types";
import { useLoad, usePoll } from "../lib/hooks";
import { Empty, ErrorNote, Loading } from "../components/ui";
import { AGENTS, AgentIcon, agentStatus } from "../components/agents";
import { AgentChips, AgentPanel, Scene, Timeline } from "../components/lab";
import { Pipeline, StatusStack } from "../components/pipeline";
import { cleanText } from "../lib/sanitize";

const reduced = () => typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const read = (k: string) => { try { return window.localStorage.getItem(k); } catch { return null; } };
const write = (k: string, v: string) => { try { window.localStorage.setItem(k, v); } catch { /* display preference only */ } };

/** The Live Research Lab. Every visual is derived from GET /activity (task counts and task rows). Nothing here calls a model or starts work. */
export function LabTab({ client, projectId, go }: { client: ApiClient; projectId: string; go: (tab: string) => void }) {
  const first = useLoad(() => client.activity(projectId), [client, projectId]);
  const [fresh, setFresh] = useState<Activity | null>(null);
  const [view, setView] = useState<"lab" | "dashboard">(read("rm-labview") === "dashboard" ? "dashboard" : "lab");
  const [paused, setPaused] = useState(read("rm-labpause") === "1" || reduced());
  const [sel, setSel] = useState<string | null>(null);
  const data = fresh ?? first.data;
  const running = AGENTS.some((a) => agentStatus(a.id, data?.by_agent).running > 0);
  // Read-only refresh while the server reports running tasks; stops as soon as none are running. Respects MIN_POLL_MS and Retry-After.
  const poll = usePoll(async () => { const a = await client.activity(projectId); setFresh(a); return !AGENTS.some((x) => agentStatus(x.id, a.by_agent).running > 0); }, running);
  const setV = (v: "lab" | "dashboard") => { setView(v); write("rm-labview", v); };
  const togglePause = () => { write("rm-labpause", paused ? "0" : "1"); setPaused(!paused); };

  const sts = AGENTS.map((a) => agentStatus(a.id, data?.by_agent));
  const working = sts.filter((s) => s.state === "working").length, waiting = sts.reduce((n, s) => n + s.queued, 0), alerts = sts.reduce((n, s) => n + s.alerts, 0);
  const anyTasks = sts.some((s) => s.total > 0);
  return (
    <div className={`lab ${paused ? "paused" : ""}`} data-view={view}>
      <div className="labbar">
        <div className="seg" role="group" aria-label="View"><button aria-pressed={view === "lab"} onClick={() => setV("lab")}>Live lab</button><button aria-pressed={view === "dashboard"} onClick={() => setV("dashboard")}>Dashboard</button></div>
        <button className="ghost" aria-pressed={paused} onClick={togglePause}>{paused ? "Play animation" : "Pause animation"}</button>
        <span className="muted livenote" role="status">{running ? "Live: refreshing while tasks are running" : "No task is running; showing the last recorded state"}</span>
      </div>
      {first.loading && <Loading what="lab" />}
      <ErrorNote error={first.error} />
      {poll.rateLimitedFor !== null && <div className="callout warn" role="status">Rate limited: pausing updates for {poll.rateLimitedFor}s.</div>}
      {data && (
        <>
          <p className="labsummary" aria-live="polite"><strong>{working}</strong> agent(s) working · <strong>{waiting}</strong> task(s) waiting · <strong>{alerts}</strong> need attention</p>
          {!anyTasks && <Empty>No agent has run in this project yet. The office stays quiet until the server records tasks.</Empty>}
          {view === "lab" ? (
            <div className="labgrid">
              <div className="labscene card"><Scene by={data.by_agent} selected={sel} onSelect={(id) => setSel(sel === id ? null : id)} />
                <ul className="legend" aria-label="What the animations mean">
                  <li><i className="lg lg-work" /> running task</li><li><i className="lg lg-queue" /> queued tasks (paper stack)</li><li><i className="lg lg-flow" /> documents moving: upstream work finished, downstream task waiting or running</li><li><i className="lg lg-ok" /> finished</li><li><i className="lg lg-alert" /> failed or needs review</li>
                </ul>
                <p className="muted small">Animation shows what the server recorded; it never plays a result that did not happen.</p>
              </div>
              {sel && <AgentPanel id={sel} activity={data} onClose={() => setSel(null)} onReport={() => go("Report")} />}
            </div>
          ) : (
            <div>
              <h3>Research pipeline</h3><Pipeline byAgent={data.by_agent} />
              <h3>Agents</h3>
              <div className="agents">{AGENTS.map((d) => { const a = agentStatus(d.id, data.by_agent); return (
                <button key={d.id} className={`card small agentcard st-${a.state}`} onClick={() => setSel(sel === d.id ? null : d.id)} aria-pressed={sel === d.id} style={{ ["--agent" as string]: d.color }}>
                  <span className="row"><AgentIcon id={d.id} tile /><strong>{d.label}</strong></span><span className="muted">{cleanText(d.role)}</span><StatusStack counts={data.by_agent[d.id] ?? {}} /></button>); })}</div>
              {sel && <AgentPanel id={sel} activity={data} onClose={() => setSel(null)} onReport={() => go("Report")} />}
              <h3>Agent activity timeline</h3><Timeline tasks={data.tasks} />
            </div>
          )}
          {view === "lab" && <AgentChips by={data.by_agent} selected={sel} onSelect={(id) => setSel(sel === id ? null : id)} />}
          {data.truncated && <p className="muted">Showing the most recent tasks only.</p>}
        </>
      )}
    </div>
  );
}
