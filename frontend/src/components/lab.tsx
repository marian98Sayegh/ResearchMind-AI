import type { ReactNode } from "react";
import type { Activity } from "../api/types";
import { cleanText, microUsd, show } from "../lib/sanitize";
import { AGENTS, AgentIcon, STATE_WORD, agentDef, agentStatus, type AgentState, type ByAgent } from "./agents";

type Task = Activity["tasks"][number];
const GRID: [number, number][] = [[0, 0], [1, 0], [2, 0], [2, 1], [1, 1], [0, 1], [0, 2], [1, 2], [2, 2]];
const iso = (gx: number, gy: number): [number, number] => [480 + (gx - gy) * 150, 96 + (gx + gy) * 76];
export const SKIN = ["#f1c8a0", "#d9a577", "#a86f46", "#f4d3b8", "#8a5a3b", "#e8b88f", "#c98f64", "#f0c9a8", "#b9794f"];
const STATIONS = AGENTS.map((a, i) => ({ ...a, pos: iso(...GRID[i]), skin: SKIN[i] }));
type Station = (typeof STATIONS)[number];

/** Headgear and a prop: each character is recognisable at a glance, independent of colour. */
export function Head({ id, skin }: { id: string; skin: string }) {
  const face = <circle r="8" cy="-34" fill={skin} />;
  switch (id) {
    case "research": return <>{face}<path d="M-9-37a9 9 0 0118 0z" fill="#075985" /><rect x="-3" y="-38" width="15" height="3" rx="1.5" fill="#075985" /></>;
    case "analysis": return <>{face}<path d="M-8-37a8 8 0 0116 0z" fill="#4c1d95" /><circle cx="-3.2" cy="-34" r="2.6" fill="none" stroke="#1e1b4b" strokeWidth="1" /><circle cx="3.2" cy="-34" r="2.6" fill="none" stroke="#1e1b4b" strokeWidth="1" /><circle cy="-44" r="3.5" fill="#4c1d95" /></>;
    case "verification": return <>{face}<path d="M-8-36a8 8 0 0116 0z" fill="#064e3b" /><rect x="-8" y="-36" width="16" height="4" rx="2" fill="#a7f3d0" opacity=".85" /></>;
    case "redundancy": return <>{face}<path d="M-8-36a8 8 0 0116 0z" fill="#713f12" /><circle cx="-9" cy="-38" r="3.4" fill="#713f12" /><circle cx="9" cy="-38" r="3.4" fill="#713f12" /></>;
    case "contradiction": return <>{face}<path d="M-8-36l2-8 3 6 3-8 3 8 3-6 2 8z" fill="#7c2d12" /></>;
    case "critic": return <>{face}<ellipse cx="-2" cy="-41" rx="10" ry="4" fill="#9d174d" /><circle cx="-2" cy="-46" r="1.6" fill="#9d174d" /></>;
    case "synthesis": return <>{face}<path d="M-8-36a8 8 0 0116 0v12h-4v-8h-8v8h-4z" fill="#312e81" /></>;
    case "evaluation": return <>{face}<path d="M-8-36a8 8 0 0116 0z" fill="#134e4a" /><rect x="-8.5" y="-37" width="17" height="3" fill="#5eead4" /></>;
    default: return <>{face}<path d="M-9-35a9 9 0 0118 0z" fill="#f59e0b" /><rect x="-11" y="-36" width="22" height="3" rx="1.5" fill="#d97706" /></>;
  }
}

/** The working prop. Rendered, and animated, ONLY while the server reports a running task for this agent. */
function Action({ id }: { id: string }) {
  const c = { fill: "none", stroke: "currentColor", strokeWidth: 1.8, strokeLinecap: "round", strokeLinejoin: "round" } as const;
  switch (id) {
    case "research": return <g className="act act-research"><rect x="-9" y="-8" width="14" height="17" rx="2" fill="#fff" stroke="#94a3b8" /><g className="lens"><circle cx="2" cy="2" r="5" {...c} /><path d="M6 6l4 4" {...c} /></g></g>;
    case "analysis": return <g className="act act-analysis"><path d="M-12-6h11v14h-11zM1-6h11v14H1z" fill="#fff" stroke="#94a3b8" /><path d="M-9-2h6M-9 2h6M4-2h6M4 2h6" stroke="#a78bfa" strokeWidth="1.4" /></g>;
    case "verification": return <g className="act act-verification"><circle r="10" fill="#ecfdf5" stroke="currentColor" strokeWidth="1.5" /><path d="M-5 0l3.5 3.5L5-3" {...c} pathLength={1} /></g>;
    case "redundancy": return <g className="act act-redundancy"><rect className="m1" x="-12" y="-7" width="11" height="14" rx="2" fill="#fef9c3" stroke="#ca8a04" /><rect className="m2" x="1" y="-7" width="11" height="14" rx="2" fill="#fef9c3" stroke="#ca8a04" /></g>;
    case "contradiction": return <g className="act act-contradiction"><path className="a1" d="M-12-3h18l-4-4" {...c} /><path className="a2" d="M12 4H-6l4 4" {...c} /></g>;
    case "critic": return <g className="act act-critic"><rect x="-10" y="-8" width="20" height="16" rx="2" fill="#fff" stroke="#94a3b8" /><path className="pen" d="M-6 4l3-5 3 5 3-5 3 5" stroke="#ec4899" strokeWidth="1.6" fill="none" /></g>;
    case "synthesis": return <g className="act act-synthesis"><rect className="s1" x="-10" y="2" width="20" height="5" rx="1.5" fill="#c7d2fe" stroke="#6366f1" /><rect className="s2" x="-10" y="-4" width="20" height="5" rx="1.5" fill="#e0e7ff" stroke="#6366f1" /><rect className="s3" x="-10" y="-10" width="20" height="5" rx="1.5" fill="#fff" stroke="#6366f1" /></g>;
    case "evaluation": return <g className="act act-evaluation"><path d="M-11 6a11 11 0 0122 0z" fill="#f0fdfa" stroke="#14b8a6" /><path className="needle" d="M0 6L7-3" stroke="#0f766e" strokeWidth="2" strokeLinecap="round" /></g>;
    default: return <g className="act act-optimization"><g className="gear"><circle r="6" fill="#e2e8f0" stroke="#64748b" strokeWidth="1.6" /><circle r="2" fill="#64748b" /><path d="M0-9v3M0 6v3M-9 0h3M6 0h3" stroke="#64748b" strokeWidth="2.4" strokeLinecap="round" /></g></g>;
  }
}

function Scene({ by, selected, onSelect }: { by: ByAgent | null | undefined; selected: string | null; onSelect: (id: string) => void }) {
  const st = (id: string) => agentStatus(id, by);
  const [fx, fy] = [-58, 6];
  return (
    <svg className="labsvg" viewBox="0 0 960 490" role="img" aria-label="Isometric research office with nine agent workstations. Each agent's state is listed below the scene.">
      <defs><linearGradient id="floor" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stopColor="var(--lab-floor1)" /><stop offset="1" stopColor="var(--lab-floor2)" /></linearGradient></defs>
      <polygon className="floor" points={[iso(-0.5, -0.5), iso(2.5, -0.5), iso(2.5, 2.5), iso(-0.5, 2.5)].map((p) => p.join(",")).join(" ")} fill="url(#floor)" />
      {[0, 1].flatMap((k) => [<line key={`a${k}`} className="gridline" x1={iso(-0.5, k + 0.5)[0]} y1={iso(-0.5, k + 0.5)[1]} x2={iso(2.5, k + 0.5)[0]} y2={iso(2.5, k + 0.5)[1]} />, <line key={`b${k}`} className="gridline" x1={iso(k + 0.5, -0.5)[0]} y1={iso(k + 0.5, -0.5)[1]} x2={iso(k + 0.5, 2.5)[0]} y2={iso(k + 0.5, 2.5)[1]} />])}

      {/* document routes: they flow only where the server shows finished upstream work AND queued or running downstream work */}
      {STATIONS.slice(0, -1).map((a, i) => {
        const b = STATIONS[i + 1];
        const up = st(a.id), dn = st(b.id);
        const live = up.done > 0 && dn.running + dn.queued > 0;
        const d = `M${a.pos[0]} ${a.pos[1] + 8} L${b.pos[0]} ${b.pos[1] + 8}`;
        return (
          <g key={a.id} className={`route ${live ? "live" : ""}`} data-live={live}>
            <path d={d} className="routeline" />
            {live && [0, 1].map((k) => <g key={k} className="doc" style={{ offsetPath: `path("${d}")`, animationDelay: `${k * -1.6}s` }}><rect x="-5" y="-6" width="10" height="12" rx="1.5" fill="#fff" stroke={a.color} strokeWidth="1.4" /><path d="M-2-2h4M-2 1h4" stroke={a.color} strokeWidth="1" /></g>)}
          </g>
        );
      })}

      {STATIONS.map((s, i) => <Workstation key={s.id} s={s} prev={i > 0 ? STATIONS[i - 1] : null} by={by} sel={selected === s.id} fx={fx} fy={fy} onSelect={onSelect} />)}
    </svg>
  );
}

function Workstation({ s, prev, by, sel, fx, fy, onSelect }: { s: Station; prev: Station | null; by: ByAgent | null | undefined; sel: boolean; fx: number; fy: number; onSelect: (id: string) => void }) {
  const a = agentStatus(s.id, by);
  const up = prev ? agentStatus(prev.id, by) : null;
  const fetching = a.running > 0 && !!up && up.done > 0;      // a real running task with finished upstream work: walk over to pick it up
  const [cx, cy] = s.pos;
  const dx = prev ? prev.pos[0] - s.pos[0] : 0, dy = prev ? prev.pos[1] - s.pos[1] : 0;
  const pts = (...p: number[][]) => p.map((q) => q.join(",")).join(" ");
  return (
    <g className="station" data-agent={s.id} data-state={a.state} data-selected={sel} style={{ ["--agent" as string]: s.color }} onClick={() => onSelect(s.id)}>
      <ellipse cx={cx} cy={cy + 14} rx="58" ry="26" className="spot" />
      <polygon className="desk-l" points={pts([cx - 46, cy - 14], [cx, cy + 9], [cx, cy + 23], [cx - 46, cy])} />
      <polygon className="desk-r" points={pts([cx + 46, cy - 14], [cx, cy + 9], [cx, cy + 23], [cx + 46, cy])} />
      <polygon className="desk-t" points={pts([cx, cy - 37], [cx + 46, cy - 14], [cx, cy + 9], [cx - 46, cy - 14])} />
      <rect className="mon" x={cx - 11} y={cy - 56} width="22" height="16" rx="2.5" />
      <rect className="screen" x={cx - 8.5} y={cy - 53.5} width="17" height="11" rx="1.5" />
      <path className="stand" d={`M${cx} ${cy - 40}v4`} />
      {a.running > 0 && <g transform={`translate(${cx + 20} ${cy - 28})`} style={{ color: s.color }}><Action id={s.id} /></g>}
      {a.queued > 0 && <g className="inbox" aria-hidden="true">{Array.from({ length: Math.min(a.queued, 5) }, (_, k) => <rect key={k} x={cx + 30} y={cy - 6 - k * 3.6} width="16" height="3.4" rx="1" className="sheet" />)}</g>}
      <g className="person" transform={`translate(${cx + fx} ${cy + fy})`}>
        <g className={fetching ? "walker" : a.running > 0 ? "busy" : ""} style={fetching ? { ["--dx" as string]: `${dx * 0.55}px`, ["--dy" as string]: `${dy * 0.55}px` } : undefined}>
          <ellipse cy="2" rx="11" ry="4" className="shadow" />
          <g className="body"><rect x="-4.5" y="-8" width="3.6" height="9" rx="1.5" fill="#1e293b" /><rect x="0.9" y="-8" width="3.6" height="9" rx="1.5" fill="#1e293b" />
            <rect x="-8" y="-26" width="16" height="19" rx="6" fill={s.color} /><Head id={s.id} skin={s.skin} />
            {a.running > 0 && fetching && <rect x="5" y="-20" width="8" height="10" rx="1.2" fill="#fff" stroke={s.color} />}</g>
        </g>
      </g>
      <g className="badges" transform={`translate(${cx} ${cy - 70})`}>
        {a.alerts > 0 && <g className="alert" transform="translate(16 0)"><circle r="9" /><text y="4" textAnchor="middle">!</text></g>}
        {a.done > 0 && a.state !== "working" && <g className="okb" transform={`translate(${a.alerts > 0 ? -16 : 0} 0)`}><circle r="9" /><path d="M-4 0l3 3 5-6" /></g>}
        {a.state === "working" && <g className="workb"><circle r="9" /><circle r="4.2" className="spin" /></g>}
      </g>
      <text className="stname" x={cx} y={cy + 44} textAnchor="middle">{s.label}</text>
      <text className="stsub" x={cx} y={cy + 57} textAnchor="middle">{a.state === "working" ? `${a.running} running` : a.state === "queued" ? `${a.queued} waiting` : a.state === "attention" ? `${a.alerts} need attention` : a.state === "done" ? `${a.done} done` : "idle"}</text>
    </g>
  );
}

export const TASK_GLYPH: Record<string, string> = { succeeded: "✓", completed: "✓", failed: "✕", running: "●", queued: "○", pending: "○", needs_review: "!", paused: "❚❚", cancelled: "—" };

export function Timeline({ tasks, color }: { tasks: Task[]; color?: string }) {
  if (tasks.length === 0) return <p className="muted">No tasks recorded yet.</p>;
  return (
    <ol className="timeline" aria-label="Task history">
      {tasks.map((t) => (
        <li key={t.task_id} data-status={cleanText(t.status)} style={{ ["--agent" as string]: color ?? agentDef(t.agent).color }}>
          <span className="node" aria-hidden="true">{TASK_GLYPH[t.status] ?? "·"}</span>
          <div><strong>{cleanText(t.task_type)}</strong> <span className={`pill pill-${cleanText(t.status).replace(/[^a-z0-9_]/gi, "").toLowerCase()}`}>{cleanText(t.status)}</span>
            <div className="muted">{t.model_call ? `${show(t.model_id)} · ${show(t.input_tokens)} in / ${show(t.output_tokens)} out` : "code only, no model call"}{t.retry_count ? ` · retry ${t.retry_count}/${t.max_retries}` : ""}{t.latency_ms !== null ? ` · ${t.latency_ms} ms` : ""}</div></div>
        </li>
      ))}
    </ol>
  );
}

export function AgentPanel({ id, activity, onClose, onReport }: { id: string; activity: Activity; onClose: () => void; onReport?: () => void }) {
  const d = agentDef(id), a = agentStatus(id, activity.by_agent);
  const tasks = activity.tasks.filter((t) => t.agent === id);
  const current = tasks.filter((t) => t.status === "running");
  const models = [...new Set(tasks.filter((t) => t.model_call && t.model_id).map((t) => cleanText(t.model_id)))];
  const sum = (f: (t: Task) => number | null) => tasks.reduce((x, t) => x + (f(t) ?? 0), 0);
  const modelCalls = tasks.filter((t) => t.model_call).length;
  const counts = activity.by_agent[id] ?? {};
  return (
    <aside className="agentpanel card" aria-label={`${d.label} details`} style={{ ["--agent" as string]: d.color }}>
      <header className="row"><AgentIcon id={id} size={20} tile /><div><h3 style={{ margin: 0 }}>{d.label}</h3><div className="muted">{d.role}</div></div>
        <button className="ghost sm" onClick={onClose} style={{ marginLeft: "auto" }} aria-label={`Close ${d.label} details`}>Close</button></header>
      <p><span className={`statebadge st-${a.state}`}>{STATE_WORD[a.state]}</span> <span className="muted">{d.station}</span></p>
      <div className="cols"><div><h5>Current task</h5>
      {current.length ? <ul className="plainlist">{current.map((t) => <li key={t.task_id}>{cleanText(t.task_type)} <span className="pill pill-running">running</span></li>)}</ul>
        : <p className="muted">{a.queued ? `Nothing running; ${a.queued} task(s) waiting in the queue.` : "No task is running."}</p>}
      <h5>Results so far</h5>
      <p className="resultline">{Object.keys(counts).length ? Object.entries(counts).map(([k, v]) => `${v} ${cleanText(k)}`).join(" · ") : "no tasks yet"}</p>
      {id === "synthesis" && a.done > 0 && onReport && <button className="sm" onClick={onReport}>Open the report</button>}
      <h5>Model and usage {activity.truncated ? "(recent tasks)" : ""}</h5>
      <dl className="usage">
        <dt>Model</dt><dd>{models.length ? models.join(", ") : tasks.length ? "none (code only)" : "—"}</dd>
        <dt>Model calls</dt><dd>{tasks.length ? modelCalls : "—"}</dd>
        <dt>Tokens in / out</dt><dd>{modelCalls ? `${sum((t) => t.input_tokens).toLocaleString()} / ${sum((t) => t.output_tokens).toLocaleString()}` : "—"}</dd>
        <dt>Cost</dt><dd>{modelCalls ? microUsd(sum((t) => t.actual_microusd)) : "—"}</dd>
      </dl>
      </div><div><h5>Activity history</h5>
      <Timeline tasks={tasks} color={d.color} /></div></div>
    </aside>
  );
}

export const STATE_ORDER: AgentState[] = ["working", "queued", "attention", "done", "idle"];

export function AgentChips({ by, selected, onSelect }: { by: ByAgent | null | undefined; selected: string | null; onSelect: (id: string) => void }): ReactNode {
  return (
    <ul className="chips" aria-label="Agents">
      {AGENTS.map((d) => {
        const a = agentStatus(d.id, by);
        return (
          <li key={d.id}><button className={`agentchip st-${a.state}`} aria-pressed={selected === d.id} onClick={() => onSelect(d.id)} style={{ ["--agent" as string]: d.color }}
            aria-label={`${d.label}: ${STATE_WORD[a.state]}${a.running ? `, ${a.running} running` : ""}${a.queued ? `, ${a.queued} waiting` : ""}${a.alerts ? `, ${a.alerts} need review` : ""}`}>
            <AgentIcon id={d.id} size={16} tile /><span>{d.label}</span><span className="dotstate" aria-hidden="true" />
          </button></li>
        );
      })}
    </ul>
  );
}

export { Scene };
