import { useMemo } from "react";
import { agentDef } from "./agents";
import { Head, SKIN } from "./lab";
import { AGENTS } from "./agents";

/** "The Living Research Lab": an illustrative journey of one paper. It is drawn from original vector pieces and driven by a chapter number only; it is not connected to any real project or run. */
export interface Chapter { title: string; text: string }
export const CHAPTERS: Chapter[] = [
  { title: "Discovery", text: "A scout searches the free scholarly sources you approved, removes duplicates, and queues candidate papers within your daily cap." },
  { title: "Document analysis", text: "The reader opens an accepted paper (titles and abstracts today) and looks for claims worth checking." },
  { title: "Evidence extraction", text: "Each claim is lifted out with a verbatim quote and its source, so it can be checked later." },
  { title: "Verification", text: "The quote and numbers are checked in code, then a model judges support. Claims that fail never reach the report." },
  { title: "Conflicting findings", text: "When two papers disagree, both are kept side by side. The system flags the conflict; it does not decide who is right." },
  { title: "Agent discussion", text: "A critic challenges over-general claims before anything is written." },
  { title: "Report assembly", text: "The author builds the report from verified claims only, each with its citations." },
];

type P = [number, number];
// desk reference (front-bottom centre) for each station; characters stand at the side of their desk
const DESK: Record<string, P> = { research: [140, 420], analysis: [310, 350], verification: [490, 300], contradiction: [685, 312], redundancy: [655, 200], critic: [865, 352], synthesis: [1000, 420] };
const CHAR: Record<string, P> = { research: [48, 430], analysis: [218, 360], verification: [398, 310], contradiction: [592, 322], redundancy: [562, 210], critic: [772, 362], synthesis: [908, 430], evaluation: [1078, 392], optimization: [1150, 392] };
// where the sheet of paper sits at each chapter (0 = overview), and where the camera looks on narrow screens
const PAPER: P[] = [[140, 374], [140, 374], [310, 304], [310, 304], [490, 254], [685, 266], [865, 306], [1000, 374]];
const FOCUS = [600, 150, 310, 330, 490, 680, 800, 1000];
export const focusX = (ch: number) => FOCUS[ch] ?? 600;
// who walks a document to whom when a chapter begins
const CARRY: Record<number, [string, string]> = { 2: ["research", "analysis"], 4: ["analysis", "verification"], 5: ["verification", "contradiction"], 7: ["critic", "synthesis"] };
const WHO: Record<number, string[]> = { 0: [], 1: ["research"], 2: ["analysis"], 3: ["analysis"], 4: ["verification"], 5: ["contradiction", "redundancy"], 6: ["contradiction", "critic"], 7: ["synthesis", "evaluation", "optimization"] };
const NOTES: { ch: number; x: number; y: number; t: string; k?: "ok" | "no" | "warn" | "quote" }[] = [
  { ch: 1, x: 150, y: 292, t: "searching free sources" }, { ch: 1, x: 60, y: 335, t: "duplicate removed", k: "no" },
  { ch: 2, x: 312, y: 236, t: "reading the abstract" }, { ch: 2, x: 400, y: 262, t: "claim found", k: "ok" },
  { ch: 3, x: 330, y: 205, t: "“…a verbatim quote…”", k: "quote" }, { ch: 3, x: 250, y: 168, t: "claim → quote → source" },
  { ch: 4, x: 490, y: 216, t: "quote found ✓", k: "ok" }, { ch: 4, x: 520, y: 186, t: "numbers match ✓", k: "ok" }, { ch: 4, x: 405, y: 236, t: "unsupported ✗", k: "no" },
  { ch: 5, x: 840, y: 214, t: "paper A ≠ paper B", k: "warn" }, { ch: 5, x: 840, y: 184, t: "kept side by side" },
  { ch: 6, x: 860, y: 262, t: "too general?", k: "warn" }, { ch: 6, x: 840, y: 184, t: "challenge → revise" },
  { ch: 7, x: 955, y: 258, t: "verified claims only", k: "ok" }, { ch: 7, x: 975, y: 228, t: "[1]  [2]  cited" },
];
const NODES: { id: string; x: number; y: number; ch: number; k?: "ok" | "no" | "warn" }[] = [
  { id: "a1", x: 292, y: 262, ch: 3 }, { id: "a2", x: 346, y: 232, ch: 3 }, { id: "a3", x: 398, y: 268, ch: 3 },
  { id: "v1", x: 470, y: 232, ch: 4, k: "ok" }, { id: "v2", x: 528, y: 256, ch: 4, k: "ok" }, { id: "x1", x: 424, y: 214, ch: 4, k: "no" },
  { id: "k1", x: 640, y: 258, ch: 5, k: "warn" }, { id: "k2", x: 732, y: 270, ch: 5, k: "warn" },
  { id: "r1", x: 880, y: 292, ch: 7, k: "ok" }, { id: "r2", x: 944, y: 322, ch: 7, k: "ok" },
];
const EDGES: [string, string, number, "warn"?][] = [["a1", "a2", 3], ["a2", "a3", 3], ["a1", "v1", 4], ["a2", "v2", 4], ["v1", "v2", 4], ["v2", "k1", 5], ["k1", "k2", 5, "warn"], ["k2", "r1", 7], ["v1", "r1", 7], ["r1", "r2", 7]];
const NODE = Object.fromEntries(NODES.map((n) => [n.id, n]));

function Person({ id, idx, ch, run, pick, on, selected }: { id: string; idx: number; ch: number; run: number; pick: (id: string, pin: boolean) => void; on: boolean; selected: boolean }) {
  const d = agentDef(id), [x, y] = CHAR[id];
  const carry = CARRY[ch]?.[0] === id ? CARRY[ch] : null;
  const to = carry ? DESK[carry[1]] : null;
  const walk = carry && to ? { ["--dx" as string]: `${to[0] - 90 - x}px`, ["--dy" as string]: `${to[1] + 14 - y}px` } : undefined;
  return (
    <g className={`person ${on ? "active" : ""} ${selected ? "sel" : ""}`} data-agent={id} style={{ ["--agent" as string]: d.color }} transform={`translate(${x} ${y})`}
      tabIndex={0} role="button" aria-label={`${d.label}: ${d.role}`} onMouseEnter={() => pick(id, false)} onFocus={() => pick(id, false)} onClick={() => pick(id, true)}
      onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(id, true); } }}>
      <ellipse cy="3" rx="22" ry="7" className="pad" /><ellipse cy="3" rx="34" ry="11" className="padglow" />
      <g key={carry ? `c${ch}-${run}` : "s"} className={carry ? "carry" : ""} style={walk}>
        <g transform="scale(1.4)"><g className={on ? "breathe" : ""} style={{ animationDelay: `${-idx * 0.7}s` }}>
          <rect x="-4.5" y="-8" width="3.6" height="9" rx="1.5" fill="#0b1020" /><rect x="0.9" y="-8" width="3.6" height="9" rx="1.5" fill="#0b1020" />
          <rect x="-8" y="-26" width="16" height="19" rx="6" fill={d.color} /><rect x="-8" y="-12" width="16" height="5" fill="#000" opacity=".18" />
          <Head id={id} skin={SKIN[AGENTS.findIndex((a) => a.id === id)]} />
          <circle cx="-2.6" cy="-34" r="1" fill="#0b1020" /><circle cx="2.6" cy="-34" r="1" fill="#0b1020" /><path d="M-2 -31.2q2 1.8 4 0" stroke="#0b1020" strokeWidth=".9" fill="none" strokeLinecap="round" />
        </g></g>
        {carry && <g className="carried"><rect x="14" y="-50" width="16" height="21" rx="2" fill="#f4efe6" stroke="#67e8f9" strokeWidth="1.5" /><path d="M18-44h8M18-40h8M18-36h5" stroke="#8b93b8" /></g>}
        <g className="hotspot" transform="translate(0 -84)"><circle r="9" className="hs1" /><circle r="3.2" className="hs2" /></g>
      </g>
      <circle cy="-40" r="46" fill="transparent" />
      {(id === "evaluation" || id === "optimization") && <text className="dlabel" y="24" textAnchor="middle">{d.label}</text>}
    </g>
  );
}

function Desk({ id, children }: { id: string; children: React.ReactNode }) {
  const d = agentDef(id), [x, y] = DESK[id];
  return (
    <g className="desk" style={{ ["--agent" as string]: d.color }} transform={`translate(${x} ${y})`}>
      <ellipse cy="14" rx="96" ry="18" className="deskpad" />
      <rect x="-84" y="-36" width="168" height="32" rx="4" className="dfront" /><polygon points="-70,-56 70,-56 84,-36 -84,-36" className="dtop" /><path d="M-84-36H84" className="dedge" />
      <g transform="translate(0 -46)">{children}</g>
      <text className="dlabel" y="26" textAnchor="middle">{d.label}</text>
    </g>
  );
}
const Lines = ({ w = 34, n = 3 }: { w?: number; n?: number }) => <>{Array.from({ length: n }, (_, i) => <path key={i} d={`M${-w / 2 + 4} ${-6 + i * 6}h${i === n - 1 ? w * 0.5 : w - 8}`} className="txt" />)}</>;

export function LabScene({ chapter, run = 0, selected, onPick }: { chapter: number; run?: number; selected: string | null; onPick: (id: string, pin: boolean) => void }) {
  const ch = chapter, vis = (n: number) => (ch >= n ? "on" : "");
  const idx = useMemo(() => Object.fromEntries(AGENTS.map((a, i) => [a.id, i])), []);
  const ppos = PAPER[ch] ?? PAPER[0];
  const active = (id: string) => (WHO[ch] ?? []).includes(id);
  const person = (id: string) => <Person key={id} id={id} idx={idx[id]} ch={ch} run={run} pick={onPick} on={active(id)} selected={selected === id} />;
  return (
    <svg className="labsvg2" viewBox="0 0 1200 520" role="img" aria-label="Illustration: one research paper travels through a laboratory from discovery to analysis, evidence extraction, verification, conflict, discussion and a final report. Not live data." data-ch={ch}>
      <defs>
        <linearGradient id="wall" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor="#0a0f22" /><stop offset="1" stopColor="#1a1440" /></linearGradient>
        <linearGradient id="floorg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor="#171a3d" /><stop offset="1" stopColor="#0c1128" /></linearGradient>
        <radialGradient id="cone" cx=".5" cy="0" r="1"><stop offset="0" stopColor="#67e8f9" stopOpacity=".28" /><stop offset="1" stopColor="#67e8f9" stopOpacity="0" /></radialGradient>
        <clipPath id="floorclip"><polygon points="0,196 1200,196 1200,520 0,520" /></clipPath>
      </defs>
      {/* depth layer 1: back wall with archive shelves and lamps */}
      <rect width="1200" height="200" fill="url(#wall)" />
      {[0, 1, 2].map((r) => <g key={r} className="shelf" transform={`translate(0 ${34 + r * 48})`}><rect width="1200" height="3" y="38" className="plank" />{Array.from({ length: 46 }, (_, i) => <rect key={i} x={12 + i * 26 + ((i * 7 + r * 3) % 5)} y={38 - 18 - ((i * 13 + r) % 14)} width={12 + ((i * 5) % 7)} height={18 + ((i * 13 + r) % 14)} rx="1.5" className={`book b${(i + r) % 4}`} />)}</g>)}
      {[220, 600, 980].map((x) => <g key={x}><path d={`M${x} 0V26`} className="cord" /><path d={`M${x - 18} 40L${x - 8} 26H${x + 8}L${x + 18} 40z`} className="lampshade" /><polygon points={`${x - 14},40 ${x + 14},40 ${x + 150},330 ${x - 150},330`} fill="url(#cone)" className="beam" /></g>)}
      {/* depth layer 2: floor in perspective */}
      <g clipPath="url(#floorclip)"><rect y="196" width="1200" height="324" fill="url(#floorg)" />
        {[-6, -4, -2, 0, 2, 4, 6, 8, 10, 12, 14].map((k) => <path key={k} d={`M${600 + (k - 4) * 12} 196L${600 + (k - 4) * 150} 520`} className="fline" />)}
        {[230, 275, 330, 400, 480].map((y) => <path key={y} d={`M0 ${y}H1200`} className="fline" />)}</g>
      <path d="M140 374C230 330 260 330 310 304S420 262 490 254 610 268 685 266 800 312 865 306 960 340 1000 374" className="route" />
      <path d="M140 374C230 330 260 330 310 304S420 262 490 254 610 268 685 266 800 312 865 306 960 340 1000 374" className={`route lit r${ch}`} pathLength={1} />

      {/* knowledge graph: claims as faceted tokens, joined by lines that light up as the paper reaches them */}
      <g className="graph">
        {EDGES.map(([a, b, from, k], i) => <path key={i} d={`M${NODE[a].x} ${NODE[a].y}L${NODE[b].x} ${NODE[b].y}`} className={`edge ${k ?? ""} ${vis(from)}`} />)}
        {NODES.map((n) => <g key={n.id} transform={`translate(${n.x} ${n.y})`} className={`node ${n.k ?? ""} ${vis(n.ch)}`}><rect x="-7" y="-7" width="14" height="14" rx="3" transform="rotate(45)" className="nface" /><rect x="-3" y="-3" width="6" height="6" rx="1.5" transform="rotate(45)" className="ncore" />{n.k === "no" && <path d="M-4-4l8 8M4-4l-8 8" className="nx" />}</g>)}
      </g>

      {/* stations */}
      <Desk id="redundancy"><g className="paper p1"><rect x="-26" y="-12" width="20" height="26" rx="2" /><Lines w={14} /></g><g className="paper p1"><rect x="4" y="-12" width="20" height="26" rx="2" /><Lines w={14} /></g></Desk>
      <Desk id="research"><g className="stack">{[0, 1, 2, 3].map((i) => <rect key={i} x={-22 + i * 2} y={-8 - i * 4} width="44" height="12" rx="2" className="paper2" />)}</g><polygon className={`scan ${ch === 1 ? "go" : ""}`} points="-56,-60 -44,-60 10,-4 -12,-4" fill="url(#cone)" /></Desk>
      <Desk id="analysis"><g className="paper p2"><rect x="-26" y="-14" width="52" height="30" rx="2" /><Lines w={40} n={4} /><rect className={`hl ${ch === 2 || ch === 3 ? "go" : ""}`} x="-20" y="-3" width="34" height="5" rx="1" /></g></Desk>
      <Desk id="verification"><g className="paper p3"><rect x="-30" y="-14" width="34" height="30" rx="2" /><Lines w={26} n={4} /></g><g className={`seal ${vis(4)}`} transform="translate(22 0)"><circle r="13" className="sealring" /><path d="M-6 0l4 4 8-9" className="sealtick" pathLength={1} /></g></Desk>
      <Desk id="contradiction"><g className={`pane ${vis(5)}`}><rect x="-52" y="-18" width="46" height="34" rx="3" /><rect x="6" y="-18" width="46" height="34" rx="3" /><Lines w={30} n={3} /><g transform="translate(58 0)"><Lines w={30} n={3} /></g><path d="M-6 -1H6" className="conflict" /></g></Desk>
      <Desk id="critic"><g className="paper p6"><rect x="-26" y="-14" width="52" height="30" rx="2" /><Lines w={40} n={4} /><path className={`markup ${vis(6)}`} d="M-18 4c4-5 8 4 12-1s8 4 12-1 8 3 12-2" pathLength={1} /></g></Desk>
      <Desk id="synthesis"><g className="report">{[0, 1, 2].map((i) => <rect key={i} className={`rpage ${ch >= 7 ? "on" : ""}`} style={{ transitionDelay: `${i * 160}ms` }} x={-24 + i * 2} y={-14 - i * 6} width="48" height="30" rx="2" />)}<text className="rmk" y={ch >= 7 ? -22 : -10} textAnchor="middle">R</text></g></Desk>
      <g className="board" transform="translate(1115 330)"><rect x="-62" y="-70" width="124" height="74" rx="5" className="bframe" /><path d="M-38 -14a38 38 0 0176 0" className="gauge" /><path className={`needle ${ch >= 7 ? "on" : ""}`} d="M0 -14L22 -42" /><rect x="-44" y="-8" width="20" height="4" rx="2" className="bar" /><rect x="-18" y="-8" width="30" height="4" rx="2" className="bar" /><rect x="18" y="-8" width="26" height="4" rx="2" className="bar" /></g>

      {/* the paper in transit */}
      <g className="token" style={{ transform: `translate(${ppos[0]}px, ${ppos[1]}px)` }}><g className="tokenfloat"><rect x="-12" y="-28" width="24" height="32" rx="3" className="tpaper2" /><path d="M-7-20h14M-7-14h14M-7-8h9" className="txt2" /><rect x="-12" y="-28" width="24" height="32" rx="3" className="tglow" /></g></g>

      {/* people */}
      {["research", "analysis", "verification", "redundancy", "contradiction", "critic", "synthesis", "evaluation", "optimization"].map(person)}

      {/* floating research annotations: only those belonging to the current chapter */}
      <g className="notes">{NOTES.map((n, i) => { const w = n.t.length * 7.2 + 16; return <g key={i} className={`note ${n.k ?? ""} ${n.ch === ch ? "on" : ""}`} transform={`translate(${n.x} ${n.y})`}><g className="notein"><rect x={-w / 2} y="-12" width={w} height="22" rx="4" /><text y="3.5" textAnchor="middle">{n.t}</text></g></g>; })}</g>
      {ch === 6 && <g className="bubbles"><g className="bub a" transform="translate(655 258)"><rect x="-20" y="-15" width="40" height="26" rx="10" /><path d="M-8 11l-8 9 14-5z" /><text y="4" textAnchor="middle">≠ ?</text></g><g className="bub b" transform="translate(800 288)"><rect x="-20" y="-15" width="40" height="26" rx="10" /><path d="M8 11l8 9-14-5z" /><text y="4" textAnchor="middle">…</text></g></g>}
    </svg>
  );
}
