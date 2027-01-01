import type { ApiClient } from "../api/client";
import type { PlanVersion } from "../api/types";
import { useAction, useLoad } from "../lib/hooks";
import { cleanText, microUsd, show } from "../lib/sanitize";
import { Empty, ErrorNote, Loading, Status, Time } from "../components/ui";
import { useCaps } from "../lib/caps";

export function PlanTab({ client, projectId, onChanged }: { client: ApiClient; projectId: string; onChanged: () => void }) {
  const versions = useLoad(() => client.planVersions(projectId), [client, projectId]);
  const caps = useCaps();
  const decide = useAction((key: string, version: number, approve: boolean) => client.decide(projectId, version, approve, key));
  async function act(v: number, approve: boolean) {
    if (await decide.run(v, approve)) { versions.reload(); onChanged(); }
  }
  return (
    <div>
      {versions.loading && <Loading what="plan versions" />}
      <ErrorNote error={versions.error} />
      <ErrorNote error={decide.error} />
      {versions.data && versions.data.versions.length === 0 && <Empty>No plan versions.</Empty>}
      {versions.data?.versions.map((v: PlanVersion) => (
        <article className="card" key={v.version} aria-label={`Plan version ${v.version}`}>
          <header className="row"><h3>Version {v.version}</h3><Status value={v.state} /></header>
          <dl className="kv">
            <dt>Question</dt><dd>{show(v.question)}</dd>
            <dt>Scope</dt><dd>{show(v.scope)}</dd>
            <dt>Sources</dt><dd>{v.approved_sources.map(cleanText).join(", ") || "—"}{v.allow_preprints ? " (preprints allowed)" : " (no preprints)"}</dd>
            <dt>Target / daily cap</dt><dd>{v.target_papers} papers / {v.daily_cap} per day</dd>
            <dt>Search attempts / debate rounds</dt><dd>{v.max_search_attempts} / {v.max_debate_rounds}</dd>
            <dt>Budget</dt><dd>{microUsd(v.budget_microusd)}</dd>
            <dt>Stopping criteria</dt><dd>{v.stopping_criteria.map(cleanText).join("; ") || "—"}</dd>
            <dt>Approved</dt><dd>{v.approved_by ? <>by {cleanText(v.approved_by)} at <Time value={v.approved_at} /></> : "not approved"}</dd>
          </dl>
          {v.state === "pending" && !caps.readOnly && (
            <div className="row">
              <button disabled={decide.busy} onClick={() => act(v.version, true)}>Approve</button>
              <button className="danger" disabled={decide.busy} onClick={() => act(v.version, false)}>Reject</button>
            </div>
          )}
        </article>
      ))}
    </div>
  );
}
