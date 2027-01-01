import type { ApiClient } from "../api/client";
import type { Contradiction } from "../api/types";
import { useLoad } from "../lib/hooks";
import { cleanText, show } from "../lib/sanitize";
import { Disclosures, Empty, ErrorNote, ExtLink, Loading, Status } from "../components/ui";

type SideT = Contradiction["left"];

/** The server records each dissent as `{claim, position}` (the retained finding's statement and where it stands). Never stringify the object itself. */
export function dissentLine(d: Record<string, unknown>): string {
  const position = cleanText(d.position ?? "").trim();
  const claim = cleanText(d.claim ?? "").trim();
  return [position, claim].filter(Boolean).join(": ") || "(no detail recorded)";
}

function Side({ side, title }: { side: SideT; title: string }) {
  const ctx = (c: Record<string, unknown>) => Object.entries(c).map(([k, v]) => `${cleanText(k)}=${cleanText(typeof v === "string" ? v : JSON.stringify(v))}`).join("; ") || "—";
  return (
    <div className="side">
      <h5>{title}{side.claims.length > 1 ? ` · ${side.claims.length} supporting claims` : ""}</h5>
      <p>{cleanText(side.statement)}</p>
      <ul className="plainlist">
        {side.claims.map((c) => (
          <li key={c.claim_id}>
            <blockquote>{cleanText(c.quote)}</blockquote>
            <p className="muted"><ExtLink href={c.paper.url}>{show(c.paper.title)}</ExtLink> ({show(c.paper.publication_year)}) · uncertainty: {show(c.uncertainty)}</p>
            <p className="muted">Context: {ctx(c.context)}</p>
            {c.limitations.length > 0 && <p className="muted">Limitations: {c.limitations.map(cleanText).join("; ")}</p>}
          </li>
        ))}
      </ul>
    </div>
  );
}

export function ContradictionsTab({ client, projectId }: { client: ApiClient; projectId: string }) {
  const list = useLoad(() => client.contradictions(projectId), [client, projectId]);
  return (
    <div>
      {list.loading && <Loading what="contradictions" />}
      <ErrorNote error={list.error} />
      {list.data && (
        <>
          <Disclosures items={list.data.disclosures} />
          {list.data.items.length === 0 && <Empty>No candidate contradictions in the current analysis.</Empty>}
          {list.data.items.map((c) => (
            <article className="card contra" key={c.pair_id} aria-label="Candidate contradiction">
              <header className="row"><h3>{cleanText(c.label)}</h3>{c.decision ? <Status value={c.decision} /> : <span className="muted">no decision yet</span>}</header>
              <p className="muted">{cleanText(c.rationale)}</p>
              <div className="two"><Side side={c.left} title="Finding A" /><Side side={c.right} title="Finding B" /></div>
              {!c.decision && c.decisions.length > 1 && <p className="muted">Review decisions differ between the underlying claim pairs: {c.decisions.map((d) => cleanText(d.outcome)).join(", ")}.</p>}
              {c.decision_rationale && <p><strong>Decision rationale:</strong> {cleanText(c.decision_rationale)}</p>}
              {c.dissent.length > 0 && (
                <div className="muted" data-testid="dissent">
                  <strong>Dissent retained:</strong>
                  <ul className="plainlist">{c.dissent.map((d, i) => <li key={i}>{dissentLine(d)}</li>)}</ul>
                </div>
              )}
            </article>
          ))}
        </>
      )}
    </div>
  );
}
