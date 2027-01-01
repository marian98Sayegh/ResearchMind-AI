import type { ReactNode } from "react";
import { ApiError, RateLimitedError } from "../api/client";
import { cleanText, safeUrl, show, UNKNOWN } from "../lib/sanitize";
import { IconAlert, IconDoc } from "./icons";

export function Banner({ mode, label, localOnly }: { mode: string; label: string; localOnly: boolean }) {
  const demo = mode === "fixture_demo" || mode === "public_demo";
  return (
    <div className={`banner ${demo ? "banner-demo" : "banner-real"}`} role="status" data-testid="mode-banner">
      <strong>{mode === "public_demo" ? "PUBLIC DEMO" : demo ? "FIXTURE DEMO" : "REAL RESEARCH DATABASE"}</strong>
      <span>{cleanText(label)}</span>
      {localOnly && <span className="chip">local only</span>}
    </div>
  );
}

/** Server-provided disclosures. If they are missing the dashboard says so instead of silently showing a report without them. */
export function Disclosures({ items }: { items: string[] | undefined | null }) {
  if (!items || items.length === 0) {
    return <div className="callout warn" role="alert" data-testid="disclosures-missing">Warning: the server returned no disclosures for this view. Do not rely on these results until they are shown.</div>;
  }
  return (
    <aside className="callout info" aria-label="Disclosures" data-testid="disclosures">
      <h4>Disclosures</h4>
      <ul>{items.map((d, i) => <li key={i}>{cleanText(d)}</li>)}</ul>
    </aside>
  );
}

export function ErrorNote({ error }: { error: ApiError | null }) {
  if (!error) return null;
  if (error instanceof RateLimitedError) return <div className="callout warn" role="alert">Rate limited. Retrying is possible after {error.retryAfter}s.</div>;
  const text: Record<string, string> = {
    not_found: "Not found (or not yours).", unauthorized: "Not authorized. Sign in again.", network_error: "Cannot reach the API. Is it running, and does CORS allow this origin?",
    not_signed_in: "Not signed in.",
  };
  return <div className="callout err" role="alert">{text[error.code] ?? `Request failed (${error.status} ${cleanText(error.code)}).`}</div>;
}

/** Skeleton placeholder with an accessible text label (screen readers hear "Loading ..."). */
export function Loading({ what }: { what: string }) {
  return (
    <div aria-busy="true" role="status">
      <span className="sr-only">Loading {what}…</span>
      <span className="skel" style={{ width: "60%" }} /><span className="skel" style={{ width: "85%" }} /><span className="skel" style={{ width: "40%" }} />
    </div>
  );
}

export function Empty({ children, error }: { children: ReactNode; error?: boolean }) {
  return <div className="emptystate">{error ? <IconAlert size={30} /> : <IconDoc size={30} />}<p className="muted" style={{ margin: 0 }}>{children}</p></div>;
}

/** A labelled progress bar. `value`/`max` come from the server; with no max (unknown) it shows nothing rather than a made-up percentage. */
export function Progress({ value, max, label, tone }: { value: number | null | undefined; max: number | null | undefined; label: string; tone?: "ok" | "warn" }) {
  if (value === null || value === undefined || !max || max <= 0) return <div className="bar" aria-hidden="true" />;
  const pct = Math.max(0, Math.min(100, Math.round((value / max) * 100)));
  return <div className={`bar ${tone ?? ""}`} role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={max} aria-valuenow={Math.min(value, max)}><span style={{ width: `${pct}%` }} /></div>;
}

export function Kpi({ label, value, sub, children }: { label: string; value: ReactNode; sub?: ReactNode; children?: ReactNode }) {
  return <div className="card kpi"><div className="label">{label}</div><div className="value">{value}</div>{children}{sub && <div className="sub">{sub}</div>}</div>;
}

const OK = "✓", BAD = "✕", WAIT = "○", REV = "!", PAUSE = "❚❚";
const GLYPH: Record<string, string> = { approved: OK, succeeded: OK, completed: OK, pass: OK, active: OK, committed: OK, analyzed: OK, failed: BAD, rejected: BAD, fail: BAD, blocked: BAD, running: "●", queued: WAIT, pending: WAIT, needs_review: REV, needs_human_review: REV, paused: PAUSE, awaiting_approval: PAUSE, proposed: WAIT, insufficient_evidence: "?" };

export function Status({ value }: { value: string | null | undefined }) {
  const v = cleanText(value);
  const key = v.replace(/[^a-z0-9_]/gi, "").toLowerCase() || "unknown";
  return <span className={`pill pill-${key}`}><span className="gl" aria-hidden="true">{GLYPH[key] ?? ""}</span>{show(v)}</span>;
}

export function ExtLink({ href, children }: { href: unknown; children: ReactNode }) {
  const u = safeUrl(href);
  return u ? <a href={u} target="_blank" rel="noopener noreferrer nofollow">{children}</a> : <span>{children}</span>;
}

/** Renders any JSON value as readable text: never "[object Object]". Objects and arrays are shown as nested lists. */
export function Value({ value, depth = 0 }: { value: unknown; depth?: number }): ReactNode {
  if (value === null || value === undefined || value === "") return <>{UNKNOWN}</>;
  if (Array.isArray(value)) {
    return value.length === 0 ? <>{UNKNOWN}</> : <ul className="plainlist">{value.map((v, i) => <li key={i}><Value value={v} depth={depth + 1} /></li>)}</ul>;
  }
  if (typeof value === "object") {
    const rows = Object.entries(value as Record<string, unknown>);
    if (rows.length === 0) return <>{UNKNOWN}</>;
    if (depth > 4) return <>{cleanText(JSON.stringify(value))}</>;
    return <dl className="nested">{rows.map(([k, v]) => <div key={k}><dt>{cleanText(k)}</dt><dd><Value value={v} depth={depth + 1} /></dd></div>)}</dl>;
  }
  return <>{cleanText(value)}</>;
}

export function Counts({ data, empty = "none" }: { data: Record<string, unknown> | undefined; empty?: string }) {
  const rows = Object.entries(data ?? {});
  if (!rows.length) return <span className="muted">{empty}</span>;
  return <dl className="counts">{rows.map(([k, v]) => <div key={k}><dt>{cleanText(k)}</dt><dd><Value value={v} /></dd></div>)}</dl>;
}

export function Time({ value }: { value: string | null | undefined }) {
  if (!value) return <>—</>;
  const d = new Date(value);
  return <time dateTime={cleanText(value)}>{isNaN(d.getTime()) ? cleanText(value) : d.toLocaleString()}</time>;
}

/** Circular progress from server numbers. With no target it renders nothing rather than an invented percentage. */
export function Ring({ value, max, label, caption }: { value: number | null | undefined; max: number | null | undefined; label: string; caption?: string }) {
  if (value === null || value === undefined || !max || max <= 0) return null;
  const pct = Math.max(0, Math.min(1, value / max)), R = 40, C = 2 * Math.PI * R;
  return (
    <div className={`ring ${value >= max ? "met" : ""}`} role="img" aria-label={`${label}: ${value} of ${max}`}>
      <svg viewBox="0 0 100 100" aria-hidden="true">
        <defs><linearGradient id="rmgrad" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stopColor="#7c6cff" /><stop offset="1" stopColor="#2fc6ef" /></linearGradient></defs>
        <circle className="trk" cx="50" cy="50" r={R} strokeWidth="9" /><circle className="val" cx="50" cy="50" r={R} strokeWidth="9" strokeDasharray={C} strokeDashoffset={C * (1 - pct)} />
      </svg>
      <div className="c" aria-hidden="true"><strong>{Math.round(pct * 100)}%</strong><span>{caption ?? "of target"}</span></div>
    </div>
  );
}

const VSEG: [string, string, string][] = [["PASS", "Pass", "#10b981"], ["FAIL", "Fail", "#ef4444"], ["INSUFFICIENT_EVIDENCE", "Insufficient evidence", "#38bdf8"], ["NEEDS_REVIEW", "Needs review", "#f59e0b"]];

/** Proportional bar + legend of claims by latest verification verdict (server counts only). */
export function VerdictBar({ claims, legend = true }: { claims: Record<string, number> | undefined | null; legend?: boolean }) {
  const c = claims ?? {};
  const known = VSEG.map(([k, l, col]) => ({ k, l, col, n: Number(c[k]) || 0 }));
  const other = Object.entries(c).filter(([k]) => !VSEG.some(([x]) => x === k)).reduce((a, [, v]) => a + (Number(v) || 0), 0);
  const total = known.reduce((a, x) => a + x.n, 0) + other;
  if (!total) return <div className="stack" aria-hidden="true" />;
  return (
    <div className="vbar">
      <div className="stack" role="img" aria-label={known.filter((x) => x.n).map((x) => `${x.n} ${x.l}`).join(", ")}>
        {known.map((x) => x.n ? <span key={x.k} style={{ width: `${(x.n / total) * 100}%`, background: x.col }} /> : null)}
        {other ? <span className="seg-none" style={{ width: `${(other / total) * 100}%` }} /> : null}
      </div>
      {legend && <ul className="vleg">{known.filter((x) => x.n).map((x) => <li key={x.k}><i style={{ background: x.col }} aria-hidden="true" />{x.l} <strong>{x.n}</strong></li>)}</ul>}
    </div>
  );
}
