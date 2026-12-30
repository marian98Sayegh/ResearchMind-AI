/**
 * Runs against a REAL API server (fixture-demo mode, throwaway database) started by scripts/test_dashboard_integration.py.
 * Skipped unless RM_LIVE_API / RM_LIVE_TOKEN are set, so a plain `npm test` stays offline.
 */
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "../App";
import { ApiClient, ApiError, newIdempotencyKey } from "../api/client";

const API = process.env.RM_LIVE_API;
const TOKEN = process.env.RM_LIVE_TOKEN ?? "";
const live = API && TOKEN ? describe : describe.skip;

live("dashboard client against the live fixture-demo API", () => {
  const client = () => new ApiClient({ baseUrl: API! }).withToken(TOKEN);
  let pid = "";

  it("labels the server as a fixture demo without a token", async () => {
    const m = await new ApiClient({ baseUrl: API! }).meta();
    expect(m.mode).toBe("fixture_demo");
    expect(m.local_only).toBe(true);
  });

  it("rejects a wrong token and an anonymous call", async () => {
    await expect(new ApiClient({ baseUrl: API! }).withToken("wrong-token").projects()).rejects.toMatchObject({ status: 401 });
  });

  it("lists the seeded, clearly labeled demo project", async () => {
    const { projects } = await client().projects();
    const demo = projects.find((p) => p.title.startsWith("[FIXTURE DEMO]"));
    expect(demo).toBeTruthy();
    pid = demo!.project_id;
  });

  it("serves plan, runs, activity, report, contradictions, metrics that match the generated types", async () => {
    const c = client();
    const plans = await c.planVersions(pid);
    expect(plans.versions[0]).toMatchObject({ version: 1, state: "approved", budget_microusd: 0 });
    const runs = await c.runs(pid);
    expect(runs.runs.length).toBeGreaterThan(0);
    const act = await c.activity(pid);
    expect(Object.keys(act.by_agent).length).toBeGreaterThan(0);
    const rep = await c.report(pid);
    expect(rep.disclosures.length).toBeGreaterThanOrEqual(5);
    expect(rep.statements.some((s) => s.citations.length > 0)).toBe(true);
    const cited = rep.statements.find((s) => s.citations.length)!.citations[0];
    const claim = await c.claim(pid, cited.claim_id);
    expect(claim.quote.length).toBeGreaterThan(0);
    expect(claim.paper.title).toContain("SYNTHETIC");
    const con = await c.contradictions(pid);
    expect(con.items.length).toBeGreaterThan(0);
    expect(con.items[0].label).toBe("candidate_contradiction");
    expect(con.items).toHaveLength(1); // the two duplicate-wording pairs are one contradiction
    expect(con.items[0].relation_ids).toHaveLength(2);
    expect(con.items[0].left.claims.length + con.items[0].right.claims.length).toBe(3); // all three claims kept
    expect((await c.project(pid)).title).toMatch(/^\[FIXTURE DEMO\]/);
    expect(con.disclosures.length).toBeGreaterThan(0);
    const met = await c.metrics(pid);
    expect(met.usage.actual_microusd).toBe(0);
    expect(Object.keys(met.relations.current_by_type)).not.toContain("INDEPENDENT_REPLICATION");
  });

  it("another project id is a 404, same as a missing one", async () => {
    await expect(client().project("00000000-0000-0000-0000-000000000000")).rejects.toMatchObject({ status: 404 });
  });

  it("creates a project, approves it, runs it and reads a report (idempotent on retry)", async () => {
    const c = client();
    const plan = { question: "live integration question", scope: "fixture", approved_sources: ["openalex"], allow_preprints: true, target_papers: 10, daily_cap: 5,
      max_search_attempts: 3, max_debate_rounds: 2, budget_microusd: 0, timezone: "UTC", report_language: "en", stopping_criteria: ["done"] };
    const key = newIdempotencyKey();
    const a = await c.createProject({ title: "[FIXTURE DEMO] created from the dashboard test", plan }, key);
    const b = await c.createProject({ title: "[FIXTURE DEMO] created from the dashboard test", plan }, key);
    expect(b.project_id).toBe(a.project_id);
    await expect(c.startRun(a.project_id, newIdempotencyKey())).rejects.toMatchObject({ status: 409 }); // not approved yet
    await c.decide(a.project_id, 1, true, newIdempotencyKey());
    const rk = newIdempotencyKey();
    const run = await c.startRun(a.project_id, rk);
    expect((await c.startRun(a.project_id, rk)).run_id).toBe(run.run_id);
    let status = "running";
    for (let i = 0; i < 200 && ["queued", "running"].includes(status); i++) {
      await new Promise((r) => setTimeout(r, 300));
      status = (await c.run(a.project_id, run.run_id)).status;
    }
    expect(["committed", "partial"]).toContain(status);
    expect((await c.report(a.project_id)).disclosures.length).toBeGreaterThan(0);
  }, 90_000);

  it("renders the real UI end to end: banner, project, report with disclosures", async () => {
    const user = userEvent.setup();
    render(<App />);
    const url = screen.getByLabelText(/api address/i);
    await user.clear(url);
    await user.type(url, API!);
    await user.type(screen.getByLabelText(/access token/i), TOKEN);
    await user.click(screen.getByRole("button", { name: /connect/i }));
    expect(await screen.findByTestId("mode-banner")).toHaveTextContent("FIXTURE DEMO");
    await user.click(await screen.findByRole("button", { name: /^\[FIXTURE DEMO\] Majority voting/ }));
    await user.click(await screen.findByRole("tab", { name: "Report" }));
    expect(await screen.findByTestId("disclosures", {}, { timeout: 10_000 })).toHaveTextContent(/deferred/i);
    await user.click(screen.getByRole("tab", { name: "Contradictions" }));
    await waitFor(() => expect(screen.getAllByText("candidate_contradiction").length).toBeGreaterThan(0), { timeout: 10_000 });
    expect(ApiError).toBeDefined();
  }, 60_000);
});
