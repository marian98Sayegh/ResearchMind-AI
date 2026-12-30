import type { ReactNode } from "react";

/** The nine research agents: one colour, one glyph, one role each. Identity is static; STATE always comes from the server's task counts. */
export interface AgentDef { id: string; label: string; role: string; color: string; glyph: ReactNode; station: string }

const g = (d: ReactNode) => d;
export const AGENTS: AgentDef[] = [
  { id: "research", label: "Scout", role: "Finds candidate papers in free sources", color: "#0ea5e9", station: "Search desk", glyph: g(<><circle cx="10.5" cy="10.5" r="5.5" /><path d="M15 15l5 5" /></>) },
  { id: "analysis", label: "Reader", role: "Reads papers and extracts claims with quotes", color: "#8b5cf6", station: "Reading desk", glyph: g(<><path d="M4 5h6a3 3 0 013 3v11a2 2 0 00-2-2H4zM20 5h-6a3 3 0 00-3 3v11a2 2 0 012-2h7z" /></>) },
  { id: "verification", label: "Verifier", role: "Checks every claim against its evidence", color: "#10b981", station: "Verification bench", glyph: g(<><path d="M12 3l8 3v6c0 4.5-3.2 7.8-8 9-4.8-1.2-8-4.5-8-9V6z" /><path d="M8.5 12l2.5 2.5 4.5-5" /></>) },
  { id: "redundancy", label: "Matcher", role: "Groups claims that say the same thing", color: "#eab308", station: "Matching table", glyph: g(<><rect x="4" y="4" width="11" height="11" rx="2" /><rect x="9" y="9" width="11" height="11" rx="2" /></>) },
  { id: "contradiction", label: "Contrast", role: "Finds claims that disagree", color: "#f97316", station: "Debate table", glyph: g(<><path d="M4 8h13l-3-3M20 16H7l3 3" /></>) },
  { id: "critic", label: "Critic", role: "Challenges weak or over-reaching claims", color: "#ec4899", station: "Review desk", glyph: g(<><path d="M4 20l1-4 10-10 3 3-10 10zM14 7l3 3" /></>) },
  { id: "synthesis", label: "Author", role: "Assembles the report from verified claims", color: "#6366f1", station: "Report press", glyph: g(<><path d="M12 3l9 5-9 5-9-5zM3 13l9 5 9-5M3 17.5l9 5 9-5" /></>) },
  { id: "evaluation", label: "Assessor", role: "Scores the run against the benchmark", color: "#14b8a6", station: "Scoring desk", glyph: g(<><path d="M4 16a8 8 0 1116 0" /><path d="M12 16l4-5" /></>) },
  { id: "optimization", label: "Tuner", role: "Proposes improvements for human approval", color: "#64748b", station: "Workbench", glyph: g(<><path d="M5 6h9M18 6h1M5 12h3M12 12h7M5 18h11M20 18h-1" /><circle cx="16" cy="6" r="2" /><circle cx="10" cy="12" r="2" /><circle cx="18" cy="18" r="2" /></>) },
];
export const AGENT_BY_ID: Record<string, AgentDef> = Object.fromEntries(AGENTS.map((a) => [a.id, a]));
export const agentDef = (id: string): AgentDef => AGENT_BY_ID[id] ?? { id, label: id, role: "", color: "#64748b", station: "", glyph: <circle cx="12" cy="12" r="6" /> };

export function AgentIcon({ id, size = 18, tile }: { id: string; size?: number; tile?: boolean }) {
  const a = agentDef(id);
  const svg = <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{a.glyph}</svg>;
  return tile ? <span className="agent-tile" style={{ ["--agent" as string]: a.color }}>{svg}</span> : svg;
}

export type ByAgent = Record<string, Record<string, number>>;
export type AgentState = "working" | "queued" | "attention" | "done" | "idle";
export interface AgentStatus { state: AgentState; running: number; queued: number; done: number; alerts: number; total: number }

/** One agent's state from the server's task counts. Nothing is inferred beyond these counts. */
export function agentStatus(id: string, by: ByAgent | null | undefined): AgentStatus {
  const c = by?.[id] ?? {};
  const n = (...k: string[]) => k.reduce((a, x) => a + (Number(c[x]) || 0), 0);
  const running = n("running"), queued = n("queued", "pending"), done = n("succeeded", "completed"), alerts = n("failed", "needs_review");
  const total = Object.values(c).reduce((a, v) => a + (Number(v) || 0), 0);
  const state: AgentState = running ? "working" : queued ? "queued" : alerts ? "attention" : done ? "done" : "idle";
  return { state, running, queued, done, alerts, total };
}
export const STATE_WORD: Record<AgentState, string> = { working: "Working", queued: "Tasks waiting", attention: "Needs attention", done: "Done", idle: "Not run yet" };
