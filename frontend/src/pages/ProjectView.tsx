import type { ApiClient } from "../api/client";
import { useLoad } from "../lib/hooks";
import { cleanText, show } from "../lib/sanitize";
import { Counts, ErrorNote, Loading, Ring, Status } from "../components/ui";
import { PlanTab } from "./PlanTab";
import { RunsTab } from "./RunsTab";
import { ReportTab } from "./ReportTab";
import { ContradictionsTab } from "./ContradictionsTab";
import { MetricsTab } from "./MetricsTab";
import { OverviewTab } from "./OverviewTab";
import { LabTab } from "./LabTab";
import { ModelsTab } from "./ModelsTab";
import { Crumbs } from "../components/nav";
import { useCaps } from "../lib/caps";
import { navigate, TABS, tabLabel, tabSlug, wsHref, type TabSlug } from "../lib/workspace";


export function ProjectView({ client, projectId, tab }: { client: ApiClient; projectId: string; tab: TabSlug }) {
  const caps = useCaps();
  const setTab = (t: TabSlug) => navigate(wsHref(projectId, t), { replace: true }); // tabs are part of one page: they do not add Back steps
  const status = useLoad(() => client.project(projectId), [client, projectId]);
  const refresh = status.reload;
  return (
    <section className="project" aria-label="Project">
      <Crumbs trail={[{ label: "My projects", href: "#/projects" }, { label: status.data ? show(status.data.title) : "Project", href: wsHref(projectId) }, ...(tab === "overview" ? [] : [{ label: tabLabel(tab) }])]} />
      {status.error?.status === 404 && <div className="callout warn" role="status">This project does not exist or is not yours. <a href="#/projects">Go to My projects</a>.</div>}
      {status.loading && <Loading what="project" />}
      <ErrorNote error={status.error} />
      {status.data && (
        <header className="proj-head">
          <Ring value={status.data.stopping?.verified_papers} max={status.data.stopping?.target_papers} label="Verified papers toward target" caption="verified" />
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
        {TABS.map(([k, l]) => <button key={k} role="tab" aria-selected={k === tab} className={k === tab ? "on" : ""} onClick={() => setTab(k)}>{l}</button>)}
      </div>
      <div role="tabpanel" aria-label={tabLabel(tab)}>
        {tab === "overview" && <OverviewTab client={client} projectId={projectId} status={status.data} go={(t) => setTab(tabSlug(t))} />}
        {tab === "live-lab" && <LabTab client={client} projectId={projectId} go={(t) => setTab(tabSlug(t))} />}
        {tab === "plan" && <PlanTab client={client} projectId={projectId} onChanged={refresh} />}
        {tab === "runs" && <RunsTab client={client} projectId={projectId} onChanged={refresh} stopping={status.data?.stopping} />}
        {tab === "report" && <ReportTab client={client} projectId={projectId} coverage={status.data?.coverage as Record<string, Record<string, number>> | undefined} />}
        {tab === "contradictions" && <ContradictionsTab client={client} projectId={projectId} />}
        {tab === "metrics" && <MetricsTab client={client} projectId={projectId} />}
        {tab === "models" && (caps.research
          ? <ModelsTab client={client} projectId={projectId} onChanged={refresh} />
          : <div className="callout info" role="note" data-testid="models-off"><strong>Model routing is not available on the public demo.</strong> Choosing models and storing provider keys happens on your own installation, where local Ollama is the default and paid providers stay off until you approve them.</div>)}
      </div>
    </section>
  );
}
