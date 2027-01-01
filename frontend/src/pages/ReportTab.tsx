import { useState } from "react";
import type { ApiClient } from "../api/client";
import type { ClaimDetail, Statement } from "../api/types";
import { useLoad } from "../lib/hooks";
import { cleanText, show } from "../lib/sanitize";
import { Disclosures, Empty, ErrorNote, ExtLink, Loading, Status } from "../components/ui";

const GROUPS: [string, string][] = [
  ["finding", "Findings (results of the studies)"], ["divergent_finding", "Divergent findings (kept, not resolved)"],
  ["background", "Background and method statements (stated by the authors, not results)"],
  ["unclassified_claim", "Unclassified claims (type not recorded)"], ["hypothesis", "Hypotheses"],
  ["limitation", "Limitations"], ["coverage_note", "Coverage notes"],
];
const TYPE_LABEL: Record<string, string> = { empirical_finding: "empirical finding", background: "background", method_contribution: "method / contribution", unclassified: "unclassified" };

function Basis({ b }: { b: Statement["basis"][number] }) {
  const ctx = Object.entries(b.context).filter(([, v]) => v).map(([k, v]) => `${cleanText(k)}=${cleanText(v)}`).join("; ");
  return (
    <div className="basis" aria-label="Reported basis">
      <span className="pill">{TYPE_LABEL[b.claim_type] ?? cleanText(b.claim_type)}</span>{" "}
      <em>Author wording:</em> “{cleanText(b.quote)}”
      <div className="muted">Reported context: {ctx || "none reported in the extracted claim"}</div>
      {b.quantities.length > 0 && <div className="muted">Quantities: {b.quantities.map(cleanText).join(", ")}</div>}
      {b.limitations.length > 0 && <div className="muted">Limitations: {b.limitations.map(cleanText).join("; ")}</div>}
      <div className="muted">Uncertainty: {show(b.uncertainty)}</div>
    </div>
  );
}

const host = (u: unknown) => { try { return new URL(String(u)).hostname.replace(/^www\./, ""); } catch { return null; } };
const PUB: Record<string, string> = { journal_article: "Journal article", preprint: "Preprint", conference_paper: "Conference paper", review: "Review", book_chapter: "Book chapter" };

/** A cited paper as an article card: type, source, year, verification status, and the evidence behind the claim, expandable. */
export function ClaimCard({ client, projectId, claimId }: { client: ApiClient; projectId: string; claimId: string }) {
  const claim = useLoad<ClaimDetail>(() => client.claim(projectId, claimId), [client, projectId, claimId]);
  const c = claim.data;
  const verdict = c?.verification?.verdict;
  return (
    <article className="claim paper-card" aria-label="Claim detail" data-verdict={verdict ?? "none"}>
      {claim.loading && <Loading what="citation" />}
      <ErrorNote error={claim.error} />
      {c && (
        <>
          <div className="meta"><span className="pill">{PUB[c.paper.publication_type] ?? show(c.paper.publication_type)}</span><span className="muted">{show(c.paper.publication_year)}</span>{host(c.paper.url) && <span className="muted src">{host(c.paper.url)}</span>}
            {c.verification ? <Status value={c.verification.verdict} /> : <span className="pill">Not verified</span>}</div>
          <ol className="chain" aria-label="Evidence chain">
            <li><strong>Source</strong> {host(c.paper.url) ?? show(c.paper.publication_type)}</li><li className="arrow" aria-hidden="true">→</li>
            <li><strong>Claim</strong> {TYPE_LABEL[c.claim_type] ?? cleanText(c.claim_type)}</li><li className="arrow" aria-hidden="true">→</li>
            <li><strong>Evidence</strong> {c.evidence.length}</li><li className="arrow" aria-hidden="true">→</li>
            <li data-k={c.verification ? (c.verification.verdict === "PASS" ? "pass" : c.verification.verdict === "FAIL" ? "fail" : "warn") : undefined}><strong>Verdict</strong> {c.verification ? cleanText(c.verification.verdict) : "not verified"}</li>
          </ol>
          <h4 className="ptitle"><ExtLink href={c.paper.url}>{show(c.paper.title)}</ExtLink></h4>
          <p><strong>Claim:</strong> {cleanText(c.statement)} <span className="pill">{TYPE_LABEL[c.claim_type] ?? cleanText(c.claim_type)}</span></p>
          <blockquote>{cleanText(c.quote)}</blockquote>
          {c.verification && <p className="muted">Verifier: {cleanText(c.verification.rationale)}</p>}
          <p className="muted">Uncertainty: {show(c.uncertainty)} · Context: {Object.entries(c.context).map(([k, v]) => `${cleanText(k)}=${cleanText(typeof v === "string" ? v : JSON.stringify(v))}`).join("; ") || "—"}</p>
          {c.limitations.length > 0 && <p className="muted">Limitations: {c.limitations.map(cleanText).join("; ")}</p>}
          {c.evidence.map((e) => (
            <details key={e.evidence_id}><summary>Evidence ({show(e.locator)}, access {show(e.access_level)})</summary>
              <blockquote>{cleanText(e.content)}</blockquote><p className="muted">Source: <ExtLink href={e.source_url}>{cleanText(e.source_url)}</ExtLink></p></details>
          ))}
        </>
      )}
    </article>
  );
}

function StatementView({ s, client, projectId }: { s: Statement; client: ApiClient; projectId: string }) {
  const [open, setOpen] = useState<string | null>(null);
  return (
    <li>
      <p>{cleanText(s.text)}</p>
      {s.citations.length > 0 && (
        <p className="cites">{s.citations.map((c, i) => (
          <button key={c.claim_id + c.verification_id} className="cite" aria-expanded={open === c.claim_id} onClick={() => setOpen(open === c.claim_id ? null : c.claim_id)}>[{i + 1}]</button>
        ))}</p>
      )}
      {(s.basis ?? []).length > 0 && <div>{(s.basis ?? []).map((b) => <Basis key={b.claim_id} b={b} />)}</div>}
      {open && <ClaimCard client={client} projectId={projectId} claimId={open} />}
    </li>
  );
}

const BADGE: Record<string, [string, string]> = {
  finding: ["pill-pass", "Verified"], divergent_finding: ["pill-needs_review", "Conflicting, kept side by side"], background: ["", "Background"], unclassified_claim: ["", "Type not recorded"],
};
const num = (v: unknown) => (typeof v === "number" ? v : 0);

/** The state of the claim pool, from the server's coverage counts: what passed verification, what was rejected (and so is NOT in this report), what awaits review. */
function Verdicts({ claims, findings, divergent }: { claims: Record<string, number> | undefined; findings: number; divergent: number }) {
  if (!claims || Object.keys(claims).length === 0) return null;
  const review = Object.entries(claims).filter(([k]) => k !== "PASS" && k !== "FAIL").reduce((a, [, v]) => a + num(v), 0);
  return (
    <section className="verdicts" aria-label="Claim outcomes">
      <div className="card"><span className="pill pill-pass">Verified</span><div className="kpi"><div className="value">{num(claims.PASS)}</div><div className="sub">claims passed; {findings} appear as findings below</div></div></div>
      <div className="card"><span className="pill pill-fail">Rejected</span><div className="kpi"><div className="value">{num(claims.FAIL)}</div><div className="sub">failed the quote, number or support check; never shown as findings</div></div></div>
      <div className="card"><span className="pill pill-needs_review">Needs review</span><div className="kpi"><div className="value">{review}</div><div className="sub">not yet decided</div></div></div>
      <div className="card"><span className="pill pill-rejected">Conflicts</span><div className="kpi"><div className="value">{divergent}</div><div className="sub">divergent findings kept side by side</div></div></div>
    </section>
  );
}

export function ReportTab({ client, projectId, coverage }: { client: ApiClient; projectId: string; coverage?: Record<string, Record<string, number>> }) {
  const report = useLoad(() => client.report(projectId), [client, projectId]);
  const r = report.data;
  return (
    <div>
      {report.loading && <Loading what="report" />}
      {report.error?.status === 404 ? <Empty>No report yet. Approve a plan and start a run.</Empty> : <ErrorNote error={report.error} />}
      {r && (
        <>
          <header className="row"><h3>Latest report</h3><Status value={r.status} /></header>
          <Verdicts claims={coverage?.claims} findings={r.statements.filter((x) => x.kind === "finding").length} divergent={r.statements.filter((x) => x.kind === "divergent_finding").length} />
          {r.stale && <div className="callout warn" role="alert" data-testid="stale">This report is stale: claims were re-verified after it was written. Run again for a current report.</div>}
          <Disclosures items={r.disclosures} />
          {r.statements.length === 0 && <Empty>The report has no statements.</Empty>}
          {GROUPS.map(([kind, label]) => {
            const items = r.statements.filter((s) => s.kind === kind);
            return items.length === 0 ? null : (
              <section key={kind} aria-label={label} className={`sec-${kind}`}><h4>{label} {BADGE[kind]?.[0] !== undefined && BADGE[kind][0] ? <span className={`pill ${BADGE[kind][0]}`}>{BADGE[kind][1]}</span> : null}</h4><ul className="statements">{items.map((s, i) => <StatementView key={i} s={s} client={client} projectId={projectId} />)}</ul></section>
            );
          })}
          {r.statements.some((s) => !GROUPS.some(([k]) => k === s.kind)) && <p className="muted">Some statements have a kind this dashboard does not know and are not shown.</p>}
          {r.markdown && <details><summary>Report text (plain)</summary><pre className="plain">{cleanText(r.markdown)}</pre></details>}
          <p className="muted">Report <code>{cleanText(r.report_id).slice(0, 8)}</code> from run <code>{cleanText(r.run_id).slice(0, 8)}</code>.</p>
        </>
      )}
    </div>
  );
}
