import type { ApiClient } from "../api/client";
import type { ProjectStatus } from "../api/types";
import { useLoad } from "../lib/hooks";
import { cleanText, microUsd, show } from "../lib/sanitize";
import { Counts, Kpi, Loading, Progress, Status, VerdictBar } from "../components/ui";
import { Pipeline } from "../components/pipeline";

const num = (v: unknown) => (typeof v === "number" ? v : 0);

/** Everything here is read from the server for THIS project. Where the server gave nothing, the card says "—"; there are no placeholder numbers. */
export function OverviewTab({ client, projectId, status, go }: { client: ApiClient; projectId: string; status: ProjectStatus | null | undefined; go: (tab: string) => void }) {
  const activity = useLoad(() => client.activity(projectId), [client, projectId]);
  const metrics = useLoad(() => client.metrics(projectId), [client, projectId]);
  const runs = useLoad(() => client.runs(projectId), [client, projectId]);
  const elig = useLoad(() => client.eligibility(projectId), [client, projectId]);
  const st = status?.stopping ?? null;
  const cov = (status?.coverage ?? {}) as Record<string, Record<string, number>>;
  const claims = cov.claims ?? {};
  const papers = cov.papers ?? {};
  const u = metrics.data?.usage;
  const lastRun = runs.data?.runs[0];
  return (
    <div>
      {!status && <Loading what="overview" />}
      {status && status.active_plan_version === null && (
        <div className="callout warn" role="status"><strong>No approved plan yet.</strong> <button className="sm ghost" onClick={() => go("Plan")}>Review the plan</button> before a run can start.</div>)}
      {st && !st.runs_needed && st.reason && <div className={`callout ${st.blocked_by ? "warn" : "ok"}`} role="status"><strong>{st.blocked_by ? "Next run is blocked." : "Nothing more to run."}</strong> {cleanText(st.reason)}</div>}
      <section className="grid" aria-label="Key metrics">
        <Kpi label="Verified papers" value={st ? `${st.verified_papers} / ${st.target_papers}` : "—"} sub={st?.target_met ? "target reached" : st ? "toward the approved target" : "no approved plan"}>
          <Progress value={st?.verified_papers} max={st?.target_papers} label="Verified papers toward target" tone={st?.target_met ? "ok" : undefined} />
        </Kpi>
        <Kpi label="Accepted today" value={st?.admission ? `${show(st.admission.accepted_today)} / ${show(st.admission.daily_cap)}` : "—"}
          sub={st?.admission ? `${show(st.admission.queued_papers)} queued · ${show(st.admission.timezone)} day` : undefined}>
          <Progress value={Number(st?.admission?.accepted_today)} max={Number(st?.admission?.daily_cap)} label="Daily cap used" tone="warn" />
        </Kpi>
        <Kpi label="Claims verified" value={Object.keys(claims).length ? num(claims.PASS) : "—"} sub={Object.keys(claims).length ? `${num(claims.FAIL)} rejected · ${num(claims.NEEDS_REVIEW)} need review` : "no claims yet"}>
          <ClaimStack pass={num(claims.PASS)} fail={num(claims.FAIL)} other={Object.entries(claims).filter(([k]) => k !== "PASS" && k !== "FAIL").reduce((a, [, v]) => a + num(v), 0)} />
        </Kpi>
        <Kpi label="Tokens in / out" value={u ? `${u.input_tokens.toLocaleString()} / ${u.output_tokens.toLocaleString()}` : metrics.loading ? "…" : "—"}
          sub={u ? `${u.provider_calls} model call(s) · cost ${microUsd(u.actual_microusd)}${u.models.length ? ` · ${u.models.map(cleanText).join(", ")}` : ""}` : undefined} />
      </section>

      <section className="card" aria-label="Pipeline">
        <div className="row" style={{ justifyContent: "space-between" }}><h3>Research pipeline</h3>
          <span className="muted">{lastRun ? <>Last run <Status value={lastRun.status} /></> : "no runs yet"}</span></div>
        {activity.loading ? <Loading what="pipeline" /> : <Pipeline byAgent={activity.data?.by_agent ?? null} />}
        <p className="muted">Each stage shows the task counts the server recorded for it. <button className="sm ghost" onClick={() => go("Runs & activity")}>Open activity</button></p>
      </section>

      <div className="grid">
        <section className="card" aria-label="Verification results">
          <h3>Verification results</h3>
          {Object.keys(claims).length ? <VerdictBar claims={claims} /> : <p className="muted" style={{ margin: 0 }}>No claims verified yet.</p>}
          <p className="muted">Only PASS claims can be cited in the report. <button className="sm ghost" onClick={() => go("Report")}>Open report</button></p>
        </section>
        <section className="card" aria-label="Papers">
          <h3>Papers by status</h3><Counts data={papers} empty="no papers yet" />
        </section>
        <section className="card" aria-label="Schedule">
          <h3>Daily scheduled run</h3>
          {elig.loading ? <Loading what="eligibility" /> : elig.data
            ? <p className="muted" style={{ margin: 0 }}>{elig.data.eligible ? "Eligible now" : `Not eligible: ${cleanText(elig.data.reason)}`}{elig.data.local_default ? " · local inference, $0" : " · approved paid routing"}</p>
            : <p className="muted" style={{ margin: 0 }}>Eligibility unavailable.</p>}
          <p className="muted">Runs at 07:00 Asia/Jerusalem only while the n8n workflow is enabled.</p>
        </section>
      </div>
    </div>
  );
}

function ClaimStack({ pass, fail, other }: { pass: number; fail: number; other: number }) {
  const total = pass + fail + other;
  if (!total) return <div className="stack" aria-hidden="true" />;
  const w = (n: number) => `${(n / total) * 100}%`;
  return <div className="stack" role="img" aria-label={`${pass} verified, ${fail} rejected, ${other} other`}><span className="seg-ok" style={{ width: w(pass) }} /><span className="seg-err" style={{ width: w(fail) }} /><span className="seg-warn" style={{ width: w(other) }} /></div>;
}
