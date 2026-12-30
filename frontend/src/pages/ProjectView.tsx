import { useState } from "react";
import type { ApiClient } from "../api/client";
import { useLoad } from "../lib/hooks";
import { cleanText, show } from "../lib/sanitize";
import { Counts, ErrorNote, Loading, Status } from "../components/ui";
import { PlanTab } from "./PlanTab";
import { RunsTab } from "./RunsTab";
import { ReportTab } from "./ReportTab";
import { ContradictionsTab } from "./ContradictionsTab";
import { MetricsTab } from "./MetricsTab";
import { OverviewTab } from "./OverviewTab";
import { LabTab } from "./LabTab";
import { ModelsTab } from "./ModelsTab";

const TABS = ["Overview", "Live lab", "Plan", "Runs & activity", "Report", "Contradictions", "Metrics", "Models"] as const;
type Tab = (typeof TABS)[number];

export function ProjectView({ client, projectId }: { client: ApiClient; projectId: string }) {
  const [tab, setTab] = useState<Tab>("Overview");
  const status = useLoad(() => client.project(projectId), [client, projectId]);
  const refresh = status.reload;
  return (
    <section className="project" aria-label="Project">
      {status.loading && <Loading what="project" />}
      <ErrorNote error={status.error} />
      {status.data && (
        <header className="proj-head">
          <h2>{show(status.data.title)}</h2>
          <div className="row"><Status value={status.data.status} /><span className="muted">active plan version: {show(status.data.active_plan_version)}</span></div>
          {status.data.stopping && (
            <p className="muted" data-testid="stopping-summary">
              Target: {status.data.stopping.verified_papers} of {status.data.stopping.target_papers} verified paper(s)
              {status.data.stopping.target_met ? " · reached" : ""}
              {status.data.stopping.unfinished.length ? ` · unfinished: ${status.data.stopping.unfinished.map(cleanText).join(", ")}` : ""}
            </p>
          )}
          <details><summary>Approved stopping criteria</summary>
            {status.data.stopping?.criteria.length ? <ul>{status.data.stopping.criteria.map((c, i) => <li key={i}>{cleanText(c)}</li>)}</ul> : <span className="muted">none</span>}
            <p className="muted">{cleanText(status.data.stopping?.note ?? "")}</p>
          </details>
          <details><summary>Coverage</summary>
            <h5>Papers by status</h5><Counts data={(status.data.coverage as Record<string, Record<string, number>>).papers} />
            <h5>Claims by latest verdict</h5><Counts data={(status.data.coverage as Record<string, Record<string, number>>).claims} />
          </details>
        </header>
      )}
      <div role="tablist" aria-label="Project sections" className="tabs">
        {TABS.map((t) => <button key={t} role="tab" aria-selected={t === tab} className={t === tab ? "on" : ""} onClick={() => setTab(t)}>{t}</button>)}
      </div>
      <div role="tabpanel" aria-label={cleanText(tab)}>
        {tab === "Overview" && <OverviewTab client={client} projectId={projectId} status={status.data} go={(t) => setTab(t as Tab)} />}
        {tab === "Live lab" && <LabTab client={client} projectId={projectId} go={(t) => setTab(t as Tab)} />}
        {tab === "Plan" && <PlanTab client={client} projectId={projectId} onChanged={refresh} />}
        {tab === "Runs & activity" && <RunsTab client={client} projectId={projectId} onChanged={refresh} stopping={status.data?.stopping} />}
        {tab === "Report" && <ReportTab client={client} projectId={projectId} coverage={status.data?.coverage as Record<string, Record<string, number>> | undefined} />}
        {tab === "Contradictions" && <ContradictionsTab client={client} projectId={projectId} />}
        {tab === "Metrics" && <MetricsTab client={client} projectId={projectId} />}
        {tab === "Models" && <ModelsTab client={client} projectId={projectId} onChanged={refresh} />}
      </div>
    </section>
  );
}
