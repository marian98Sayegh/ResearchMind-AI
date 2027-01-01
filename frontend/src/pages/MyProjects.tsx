import { useEffect, useState } from "react";
import type { ApiClient } from "../api/client";
import type { AuthUser, ProjectStatus, ProjectSummary } from "../api/types";
import { useLoad } from "../lib/hooks";
import { cleanText } from "../lib/sanitize";
import { Empty, ErrorNote, Kpi, Loading, Progress, Status, VerdictBar } from "../components/ui";
import { NewProject } from "./Projects";

const SHOWN = 12; // detail is fetched for this many cards; the sidebar still lists every project

export function greeting(user: AuthUser | null): string {
  const n = cleanText(user?.display_name).trim() || cleanText(user?.email).split("@")[0];
  return n ? `Welcome back, ${n}` : "Welcome back";
}

/** The signed-in home: this account's projects only (the server filters by owner), with real progress read per project. Nothing is invented. */
export function MyProjects({ client, user, onOpen }: { client: ApiClient; user: AuthUser | null; onOpen: (id: string) => void }) {
  const list = useLoad(() => client.projects(), [client]);
  const [creating, setCreating] = useState(false);
  const [detail, setDetail] = useState<Record<string, ProjectStatus | null>>({});
  const projects = list.data?.projects ?? [];
  useEffect(() => {
    let alive = true;
    void Promise.all(projects.slice(0, SHOWN).map((p) => client.project(p.project_id).then((s) => [p.project_id, s] as const, () => [p.project_id, null] as const)))
      .then((rows) => { if (alive) setDetail(Object.fromEntries(rows)); });
    return () => { alive = false; };
  }, [client, list.data]);  // eslint-disable-line react-hooks/exhaustive-deps
  const count = (f: (p: ProjectSummary) => boolean) => projects.filter(f).length;
  const met = Object.values(detail).filter((d) => d?.stopping?.target_met).length;
  return (
    <section aria-labelledby="mp-h">
      <header className="mp-head">
        <div><h1 id="mp-h">My projects</h1><p className="muted">{greeting(user)}. Only projects created under your account appear here.</p></div>
        <button onClick={() => setCreating(true)}>+ New project</button>
      </header>
      <ErrorNote error={list.error} />
      {list.loading && <Loading what="your projects" />}
      {list.data && projects.length === 0 && <Empty>You have no projects yet. Create your first research project to get started.</Empty>}
      {projects.length > 0 && (
        <div className="grid" aria-label="Summary">
          <Kpi label="Projects" value={projects.length} />
          <Kpi label="Active" value={count((p) => p.status.toLowerCase() === "active")} sub="approved and ready to run" />
          <Kpi label="Awaiting approval" value={count((p) => p.status.toLowerCase() === "awaiting_approval")} sub="need your decision" />
          <Kpi label="Target reached" value={projects.length > SHOWN ? "—" : met} sub={projects.length > SHOWN ? `shown for the first ${SHOWN}` : "verified paper target met"} />
        </div>
      )}
      <ul className="mp-grid" aria-label="Projects">
        {projects.map((p, i) => {
          const d = detail[p.project_id];
          const st = d?.stopping ?? null;
          return (
            <li key={p.project_id} className="card mp-card">
              <div className="mp-top"><Status value={p.status} />{p.active_plan_version != null && <span className="muted">plan v{p.active_plan_version}</span>}</div>
              <h3 title={cleanText(p.title)}>{cleanText(p.title)}</h3>
              {i < SHOWN ? (st
                ? <><Progress value={st.verified_papers} max={st.target_papers} label="Verified papers toward target" tone={st.target_met ? "ok" : undefined} />
                    <p className="muted">{st.verified_papers} of {st.target_papers} verified papers{st.target_met ? " · target reached" : ""}</p>
                    {d?.coverage && (d.coverage as Record<string, Record<string, number>>).claims && Object.keys((d.coverage as Record<string, Record<string, number>>).claims).length > 0 && <VerdictBar claims={(d.coverage as Record<string, Record<string, number>>).claims} legend={false} />}</>
                : <p className="muted">{d === undefined ? "Loading progress…" : (p.active_plan_version == null ? "No approved plan yet: progress starts after approval." : "Progress unavailable.")}</p>) : null}
              <p className="muted mp-meta">Plan version {p.active_plan_version ?? "—"} · created <time dateTime={p.created_at}>{cleanText(p.created_at).slice(0, 10)}</time></p>
              <button onClick={() => onOpen(p.project_id)} aria-label={`Open ${cleanText(p.title)}`}>Open</button>
            </li>
          );
        })}
      </ul>
      {creating && <NewProject client={client} onClose={() => setCreating(false)} onCreated={(id) => { setCreating(false); list.reload(); onOpen(id); }} />}
    </section>
  );
}
