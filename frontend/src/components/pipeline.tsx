import { cleanText } from "../lib/sanitize";
import { AgentIcon, agentDef } from "./agents";

/** The research pipeline as the server runs it. A stage's state comes ONLY from the task counts the server reports; no counts means "not run yet". */
export const STAGES: { key: string; label: string; agents: string[] }[] = [
  { key: "research", label: "Research", agents: ["research"] },
  { key: "analysis", label: "Analysis", agents: ["analysis"] },
  { key: "verification", label: "Verification", agents: ["verification"] },
  { key: "comparison", label: "Comparison", agents: ["redundancy", "contradiction"] },
  { key: "critic", label: "Critic", agents: ["critic"] },
  { key: "synthesis", label: "Synthesis", agents: ["synthesis"] },
  { key: "evaluation", label: "Evaluation", agents: ["evaluation", "optimization"] },
];

type ByAgent = Record<string, Record<string, number>>;

export function stageState(agents: string[], by: ByAgent): { state: "idle" | "running" | "done" | "failed"; counts: Record<string, number> } {
  const counts: Record<string, number> = {};
  for (const a of agents) for (const [k, v] of Object.entries(by[a] ?? {})) counts[k] = (counts[k] ?? 0) + (Number(v) || 0);
  const n = (k: string) => counts[k] ?? 0;
  const total = Object.values(counts).reduce((x, y) => x + y, 0);
  if (total === 0) return { state: "idle", counts };
  if (n("running") + n("queued") > 0) return { state: "running", counts };
  if (n("failed") > 0 || n("needs_review") > 0) return { state: "failed", counts };
  return { state: "done", counts };
}

const WORD = { idle: "not run yet", running: "in progress", done: "done", failed: "needs attention" } as const;

export function Pipeline({ byAgent }: { byAgent: ByAgent | null | undefined }) {
  return (
    <ol className="pipeline" aria-label="Research pipeline">
      {STAGES.map((s) => {
        const st = stageState(s.agents, byAgent ?? {});
        const detail = Object.entries(st.counts).map(([k, v]) => `${v} ${cleanText(k)}`).join(", ");
        return (
          <li key={s.key} data-state={byAgent ? st.state : "idle"} data-active={byAgent ? (st.counts.running ?? 0) > 0 : false} style={{ ["--agent" as string]: agentDef(s.agents[0]).color }}>
            <div className="icons" aria-hidden="true">{s.agents.map((a) => <AgentIcon key={a} id={a} size={16} tile />)}</div>
            <div className="stage"><span className="dot" aria-hidden="true" />{s.label}</div>
            <div className="n">{byAgent ? (st.state === "idle" ? WORD.idle : detail) : "—"}</div>
            <span className="sr-only">{byAgent ? WORD[st.state] : "unknown"}</span>
          </li>
        );
      })}
    </ol>
  );
}

/** Proportional bar of one agent's task statuses (succeeded / attention / waiting). Pure counts from the server. */
export function StatusStack({ counts }: { counts: Record<string, number> }) {
  const n = (...k: string[]) => k.reduce((a, x) => a + (Number(counts[x]) || 0), 0);
  const ok = n("succeeded", "completed"), bad = n("failed", "needs_review"), wait = n("running", "queued", "pending");
  const total = Object.values(counts).reduce((a, v) => a + (Number(v) || 0), 0);
  if (!total) return <div className="stack" aria-hidden="true" />;
  const w = (v: number) => `${(v / total) * 100}%`;
  return <div className="stack" role="img" aria-label={`${ok} succeeded, ${bad} need attention, ${wait} waiting, of ${total} tasks`}><span className="seg-ok" style={{ width: w(ok) }} /><span className="seg-err" style={{ width: w(bad) }} /><span className="seg-warn" style={{ width: w(wait) }} /></div>;
}
