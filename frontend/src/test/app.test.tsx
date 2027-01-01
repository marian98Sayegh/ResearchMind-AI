import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "../App";
import { DISCLOSURES, META_DEMO, META_REAL, fakeFetch, type Route } from "./helpers";

const PID = "11111111-1111-1111-1111-111111111111";
const XSS = `<img src=x onerror="window.__pwned=1"><script>window.__pwned=1</script>`;
const project = { project_id: PID, title: XSS, status: "active", active_plan_version: 1, created_at: "2026-01-01T00:00:00Z" };
const plan = (state: string) => ({ version: 1, state, question: XSS, scope: "s", approved_sources: ["openalex"], allow_preprints: true, target_papers: 10, daily_cap: 5, max_search_attempts: 3,
  max_debate_rounds: 2, budget_microusd: 0, timezone: "UTC", report_language: "en", stopping_criteria: ["x"], approved_by: state === "approved" ? "demo" : null, approved_at: state === "approved" ? "2026-01-01T00:00:00Z" : null });
const paper = { paper_id: "p1", title: "Paper <b>one</b>", url: "javascript:alert(1)", publication_year: 2024, publication_type: "peer_reviewed" };

function base(meta = META_DEMO, extra: Route[] = []): Route[] {
  return [
    ...extra,
    (u) => (u.pathname === "/v1/meta" ? { body: meta } : undefined),
    (u, i) => (u.pathname === "/v1/projects" && i.method === "GET" ? { body: { projects: [project] } } : undefined),
    (u) => (u.pathname === `/v1/projects/${PID}` ? { body: { project_id: PID, title: XSS, status: "active", active_plan_version: 1, coverage: { papers: { accepted: 2 }, claims: { PASS: 1 } } } } : undefined),
  ];
}

async function signIn(routes: Route[]) {
  const f = fakeFetch(routes);
  vi.stubGlobal("fetch", f.impl);
  const user = userEvent.setup();
  render(<App />);
  await user.type(screen.getByLabelText(/access token/i), "secret-token-xyz");
  await user.click(screen.getByRole("button", { name: /connect/i }));
  await screen.findByRole("navigation", { name: "Projects" });
  return { user, ...f };
}
const open = async (user: ReturnType<typeof userEvent.setup>) => {
  await user.click(await screen.findByRole("button", { name: /<img src=x/ }));
  await screen.findByRole("tablist");
  await user.click(screen.getByRole("tab", { name: "Plan" })); // the app opens on Overview; most tests start from the Plan tab
};

afterEach(() => { vi.unstubAllGlobals(); delete (window as unknown as { __pwned?: number }).__pwned; });

describe("dashboard", () => {
  it("labels fixture data prominently and clears the token field after connecting", async () => {
    await signIn(base());
    expect(screen.getByTestId("mode-banner")).toHaveTextContent("FIXTURE DEMO");
    expect(screen.queryByDisplayValue("secret-token-xyz")).toBeNull();
    expect(JSON.stringify({ ...localStorage, ...sessionStorage })).not.toContain("secret-token-xyz");
  });

  it("labels the real database differently", async () => {
    await signIn(base(META_REAL));
    expect(screen.getByTestId("mode-banner")).toHaveTextContent("REAL RESEARCH DATABASE");
    expect(screen.getByTestId("mode-banner")).not.toHaveTextContent("FIXTURE DEMO");
  });

  it("renders hostile titles and plan text as inert text", async () => {
    const { user } = await signIn(base(META_DEMO, [(u) => (u.pathname.endsWith("/plan-versions") ? { body: { versions: [plan("pending")] } } : undefined)]));
    await open(user);
    expect(document.querySelector("img[src='x']")).toBeNull();
    expect(document.querySelector("script")).toBeNull();
    expect((window as unknown as { __pwned?: number }).__pwned).toBeUndefined();
    expect((await screen.findAllByText(new RegExp("<img src=x"))).length).toBeGreaterThan(0);
  });

  it("approves a pending plan with an Idempotency-Key and shows the new state", async () => {
    let approved = false;
    const { user, calls } = await signIn(base(META_DEMO, [
      (u, i) => (u.pathname.endsWith("/decision") && i.method === "POST" ? ((approved = true), { body: { decision: "approved" } }) : undefined),
      (u) => (u.pathname.endsWith("/plan-versions") ? { body: { versions: [plan(approved ? "approved" : "pending")] } } : undefined),
    ]));
    await open(user);
    await user.click(await screen.findByRole("button", { name: "Approve" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Approve" })).toBeNull());
    const post = calls.find((c) => c.init.method === "POST")!;
    expect(JSON.parse(String(post.init.body))).toEqual({ approve: true });
    expect((post.init.headers as Record<string, string>)["Idempotency-Key"]).toMatch(/^dash-/);
  });

  it("reuses the same Idempotency-Key when a rate-limited write is retried", async () => {
    let n = 0;
    const { user, calls } = await signIn(base(META_DEMO, [
      (u, i) => (u.pathname.endsWith("/decision") && i.method === "POST" ? (n++ === 0 ? { status: 429, headers: { "Retry-After": "2" } } : { body: { decision: "approved" } }) : undefined),
      (u) => (u.pathname.endsWith("/plan-versions") ? { body: { versions: [plan("pending")] } } : undefined),
    ]));
    await open(user);
    await user.click(await screen.findByRole("button", { name: "Approve" }));
    expect(await screen.findByText(/Rate limited\. Retrying is possible after 2s/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(calls.filter((c) => c.init.method === "POST")).toHaveLength(2));
    const keys = calls.filter((c) => c.init.method === "POST").map((c) => (c.init.headers as Record<string, string>)["Idempotency-Key"]);
    expect(keys[0]).toBe(keys[1]);
  });

  it("shows every disclosure with the report, citation detail, and no clickable javascript: link", async () => {
    const { user } = await signIn(base(META_DEMO, [
      (u) => (u.pathname.endsWith("/plan-versions") ? { body: { versions: [plan("approved")] } } : undefined),
      (u) => (u.pathname.endsWith("/reports/latest") ? { body: { report_id: "r1aaaaaa", run_id: "r2bbbbbb", status: "success", stale: false, markdown: "# <script>x</script>", disclosures: DISCLOSURES,
        statements: [{ kind: "finding", text: "Voting helps <b>8%</b>", citations: [{ claim_id: "c1", verification_id: "v1", evidence_id: "e1" }] },
          { kind: "divergent_finding", text: "Voting hurts", citations: [{ claim_id: "c2", verification_id: "v2", evidence_id: "e2" }] },
          { kind: "limitation", text: "Abstracts only", citations: [] }] } } : undefined),
      (u) => (u.pathname.endsWith("/claims/c1") ? { body: { claim_id: "c1", statement: "claim", claim_kind: "empirical", quote: "q <i>x</i>", context: { locator: "abstract" }, limitations: [], uncertainty: "medium",
        paper, evidence: [{ evidence_id: "e1", locator: "abstract", access_level: "E0", source_url: "javascript:alert(1)", content: "abstract text" }], verification: { verification_id: "v1", verdict: "PASS", rationale: "ok", verifier_model: "m" } } } : undefined),
    ]));
    await open(user);
    await user.click(screen.getByRole("tab", { name: "Report" }));
    const box = await screen.findByTestId("disclosures");
    for (const d of DISCLOSURES) expect(within(box).getByText(d)).toBeInTheDocument();
    expect(screen.getByRole("region", { name: /Divergent findings/ })).toBeInTheDocument();
    expect(screen.getByText("Abstracts only")).toBeInTheDocument();
    await user.click(screen.getAllByRole("button", { name: "[1]" })[0]);
    expect(await screen.findByRole("heading", { name: "Paper <b>one</b>" })).toBeInTheDocument();
    expect(document.querySelector("a[href^='javascript']")).toBeNull();
    expect(document.querySelector("b")).toBeNull();
  });

  it("warns instead of staying silent when disclosures are missing, and flags stale reports", async () => {
    const { user } = await signIn(base(META_DEMO, [
      (u) => (u.pathname.endsWith("/plan-versions") ? { body: { versions: [] } } : undefined),
      (u) => (u.pathname.endsWith("/reports/latest") ? { body: { report_id: "r1aaaaaa", run_id: "r2bbbbbb", status: "success", stale: true, markdown: null, statements: [] } } : undefined),
    ]));
    await open(user);
    await user.click(screen.getByRole("tab", { name: "Report" }));
    expect(await screen.findByTestId("disclosures-missing")).toBeInTheDocument();
    expect(screen.getByTestId("stale")).toBeInTheDocument();
    expect(screen.queryByTestId("disclosures")).toBeNull();
  });

  it("says so when there is no report yet instead of inventing one", async () => {
    const { user } = await signIn(base(META_DEMO, [(u) => (u.pathname.endsWith("/plan-versions") ? { body: { versions: [] } } : undefined)]));
    await open(user);
    await user.click(screen.getByRole("tab", { name: "Report" }));
    expect(await screen.findByText(/No report yet/)).toBeInTheDocument();
  });

  it("shows contradictions as candidates with both sides, plus disclosures", async () => {
    const one = (id: string) => ({ claim_id: id, quote: `quote ${id}`, context: { locator: "abstract" }, paper, limitations: [`limit ${id}`], uncertainty: "medium" });
    const side = (id: string, t: string, ids: string[] = [id]) => ({ claim_id: id, statement: t, quote: `quote ${id}`, context: { locator: "abstract" }, paper, limitations: [], claims: ids.map(one) });
    const { user } = await signIn(base(META_DEMO, [
      (u) => (u.pathname.endsWith("/plan-versions") ? { body: { versions: [] } } : undefined),
      (u) => (u.pathname.endsWith("/contradictions") ? { body: { disclosures: DISCLOSURES, items: [{ pair_id: "a:b", relation_id: "rel1", relation_ids: ["rel1", "rel2"], label: "candidate_contradiction", rationale: "opposite direction", left: side("a", "improves 8%", ["a", "a2"]), right: side("b", "worsens 5%"), decision: "needs_human_review", decision_rationale: "no debater", decisions: [], dissent: [{ claim: "improves 8%", position: "left finding retained" }, { claim: "worsens 5%", position: "right finding retained" }] }] } } : undefined),
    ]));
    await open(user);
    await user.click(screen.getByRole("tab", { name: "Contradictions" }));
    expect(await screen.findByText("candidate_contradiction")).toBeInTheDocument();
    expect(screen.getByText("improves 8%")).toBeInTheDocument();
    expect(screen.getByText("worsens 5%")).toBeInTheDocument();
    expect(screen.getAllByLabelText("Candidate contradiction")).toHaveLength(1); // one card for the pair
    for (const q of ["quote a", "quote a2", "quote b"]) expect(screen.getByText(q)).toBeInTheDocument(); // every claim's quote is kept
    for (const l of ["Limitations: limit a", "Limitations: limit a2", "Limitations: limit b"]) expect(screen.getByText(l)).toBeInTheDocument();
    expect(screen.getByText(/2 supporting claims/)).toBeInTheDocument();
    // dissent arrives as {claim, position} objects (what the backend records); each must read as a sentence, never "[object Object]"
    const dissent = screen.getByTestId("dissent");
    expect(within(dissent).getByText("left finding retained: improves 8%")).toBeInTheDocument();
    expect(within(dissent).getByText("right finding retained: worsens 5%")).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/\[object Object\]/);
    expect(screen.getByTestId("disclosures")).toBeInTheDocument();
  });

  it("shows metrics exactly as served (relation labels, null cost as unknown) with disclosures", async () => {
    const { user } = await signIn(base(META_DEMO, [
      (u) => (u.pathname.endsWith("/plan-versions") ? { body: { versions: [] } } : undefined),
      (u) => (u.pathname.endsWith("/metrics") ? { body: { runs: { success: 1 }, tasks: { succeeded: 4 }, usage: { provider_calls: 0, input_tokens: 0, output_tokens: 0, actual_microusd: 0, median_latency_ms: 0, models: [] },
        decisions: {}, critiques: 0, pending_optimization_proposals: 0, latest_evaluation: null, relations: { current_by_type: { possible_independent_replication: 1, similar_wording: 2 }, stale: 3 }, coverage: { papers: {}, claims: {} }, disclosures: DISCLOSURES } } : undefined),
    ]));
    await open(user);
    await user.click(screen.getByRole("tab", { name: "Metrics" }));
    expect(await screen.findByText("possible_independent_replication")).toBeInTheDocument();
    expect(screen.getByText("similar_wording")).toBeInTheDocument();
    expect(screen.getByText("none recorded")).toBeInTheDocument();
    expect(screen.getByText(/Superseded after re-verification: 3/)).toBeInTheDocument();
    expect(screen.getByText("—", { selector: "dd" })).toBeInTheDocument(); // median latency with zero calls is unknown, not "0 ms"
    expect(screen.getByTestId("disclosures")).toBeInTheDocument();
  });

  it("tells the user when the API cannot be reached", async () => {
    vi.stubGlobal("fetch", (async () => { throw new TypeError("down"); }) as typeof fetch);
    const user = userEvent.setup();
    render(<App />);
    await user.type(screen.getByLabelText(/access token/i), "t");
    await user.click(screen.getByRole("button", { name: /connect/i }));
    expect(await screen.findByText(/Cannot reach the API/)).toBeInTheDocument();
  });

  it("preselects the local server that is actually running instead of a dead default", async () => {
    const f = fakeFetch([(u) => (u.port === "8766" && u.pathname === "/v1/meta" ? { body: META_DEMO } : undefined)]);
    vi.stubGlobal("fetch", f.impl);
    render(<App />);
    await userEvent.setup().click(screen.getByText(/developer access/i)); // the developer form probes local servers only once opened
    expect(await screen.findByRole("button", { name: /Fixture demo API · running \(demo\)/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Real API · not running/ })).toBeInTheDocument();
    await waitFor(() => expect(screen.getByLabelText(/api address/i)).toHaveValue("http://127.0.0.1:8766"));
  });

  it("never overwrites an address the user typed with the probe result", async () => {
    let release: () => void = () => {};
    const gate = new Promise<void>((r) => (release = r));
    vi.stubGlobal("fetch", (async () => { await gate; return new Response(JSON.stringify(META_DEMO), { status: 200 }); }) as typeof fetch);
    const user = userEvent.setup();
    render(<App />);
    await user.click(screen.getByText(/developer access/i));
    const url = screen.getByLabelText(/api address/i);
    await user.clear(url);
    await user.type(url, "http://127.0.0.1:9999");
    release();
    await screen.findByRole("button", { name: /Fixture demo API · running/ });
    expect(url).toHaveValue("http://127.0.0.1:9999");
  });

  const EV = (display_mode: string, mode = display_mode, note: string | null = null) => ({ mode, display_mode, models: display_mode === "live" ? ["qwen2.5:7b"] : ["fixture-model-1"], note,
    metrics: [{ name: "current_pass_claims", value: 2, unit: "claims", sample_size: 2, limitation: null }], limitations: ["Operational counts only."] });
  const METRICS = (ev: unknown) => ({ runs: { committed: 1 }, tasks: { "analysis:succeeded": 1 }, usage: { provider_calls: 3, input_tokens: 10, output_tokens: 5, actual_microusd: 0, median_latency_ms: 4, models: ["qwen2.5:7b"] },
    decisions: {}, critiques: 0, pending_optimization_proposals: 0, latest_evaluation: ev, relations: { current_by_type: {}, stale: 0 }, coverage: { papers: {}, claims: {} }, disclosures: DISCLOSURES });

  it("renders the evaluation as a table with its real origin, never as [object Object]", async () => {
    const { user } = await signIn(base(META_REAL, [
      (u) => (u.pathname.endsWith("/plan-versions") ? { body: { versions: [] } } : undefined),
      (u) => (u.pathname.endsWith("/metrics") ? { body: METRICS(EV("live", "fixture", "Recorded as 'fixture' by an earlier version")) } : undefined),
    ]));
    await open(user);
    await user.click(screen.getByRole("tab", { name: "Metrics" }));
    expect(await screen.findByTestId("eval-origin")).toHaveTextContent("LIVE LOCAL RUN");
    expect(screen.getByTestId("eval-note")).toHaveTextContent("Recorded as 'fixture'");
    expect(screen.getByText("current_pass_claims")).toBeInTheDocument();
    expect(screen.getByText(/Model\(s\) used/).nextSibling).toHaveTextContent("qwen2.5:7b");
    expect(document.body.textContent).not.toContain("[object Object]");
  });

  it("labels a synthetic fixture evaluation as such", async () => {
    const { user } = await signIn(base(META_DEMO, [
      (u) => (u.pathname.endsWith("/plan-versions") ? { body: { versions: [] } } : undefined),
      (u) => (u.pathname.endsWith("/metrics") ? { body: METRICS(EV("fixture")) } : undefined),
    ]));
    await open(user);
    await user.click(screen.getByRole("tab", { name: "Metrics" }));
    expect(await screen.findByTestId("eval-origin")).toHaveTextContent("SYNTHETIC FIXTURE");
    expect(screen.queryByTestId("eval-note")).toBeNull();
  });

  it("shows the actual model id per task, and says so when a role is code only", async () => {
    const task = (agent: string, model: string | null) => ({ run_id: "r1", task_id: agent + "1", agent, task_type: "t", status: "succeeded", retry_count: 0, max_retries: 2, model_id: model, model_call: model !== null,
      input_tokens: model ? 10 : null, output_tokens: model ? 5 : null, latency_ms: model ? 7 : null, actual_microusd: model ? 0 : null, usage_state: model ? "settled" : "released" });
    const { user } = await signIn(base(META_REAL, [
      (u) => (u.pathname.endsWith("/plan-versions") ? { body: { versions: [] } } : undefined),
      (u) => (u.pathname.endsWith("/runs") ? { body: { runs: [] } } : undefined),
      (u) => (u.pathname.endsWith("/activity") ? { body: { by_agent: { analysis: { succeeded: 1 }, critic: { succeeded: 1 } }, tasks: [task("analysis", "qwen2.5:7b"), task("critic", null)], truncated: false } } : undefined),
    ]));
    await open(user);
    await user.click(screen.getByRole("tab", { name: "Runs & activity" }));
    expect(await screen.findByText("qwen2.5:7b")).toBeInTheDocument();
    expect(screen.getByText("code only (no model)")).toBeInTheDocument();
  });

  it("disables Start run and explains when the approved target is already met", async () => {
    const stopping = { target_papers: 1, verified_papers: 1, target_met: true, unfinished: [], runs_needed: false, reason: "target reached: 1 of 1 verified paper(s), and nothing is unfinished.", criteria: ["One verified paper"], enforced: ["target_papers"], note: "Only the numeric target is enforced by code." };
    const { user } = await signIn(base(META_REAL, [
      (u) => (u.pathname === `/v1/projects/${PID}` ? { body: { project_id: PID, title: XSS, status: "active", active_plan_version: 1, coverage: { papers: {}, claims: {} }, stopping } } : undefined),
      (u) => (u.pathname.endsWith("/plan-versions") ? { body: { versions: [] } } : undefined),
      (u) => (u.pathname.endsWith("/runs") ? { body: { runs: [] } } : undefined),
      (u) => (u.pathname.endsWith("/activity") ? { body: { by_agent: {}, tasks: [], truncated: false } } : undefined),
    ]));
    await open(user);
    expect(await screen.findByTestId("stopping-summary")).toHaveTextContent("1 of 1 verified paper(s) \u00b7 reached");
    await user.click(screen.getByRole("tab", { name: "Runs & activity" }));
    expect(await screen.findByTestId("stopping-met")).toHaveTextContent("No further run is needed");
    expect(screen.getByRole("button", { name: "Start run" })).toBeDisabled();
  });

  it("shows why a run is blocked, and leaves the live card once the run has finished", async () => {
    const stopping = { target_papers: 3, verified_papers: 2, target_met: false, unfinished: [], runs_needed: false, blocked_by: "daily_cap",
      reason: "daily cap reached: 3 of 3 paper(s) accepted today (UTC). 17 queued paper(s) can be admitted when the next day starts; 2 of 3 verified so far.",
      admission: { accepted_today: 3, daily_cap: 3, open_slots: 1, queued_papers: 17, rejected_papers: 1, timezone: "UTC" }, criteria: ["x"], enforced: ["target_papers"], note: "n" };
    let finished = false;
    const run = { run_id: "run-1", plan_version: 1, status: "running", trigger_kind: "manual", triggered_at: "2026-12-28T10:00:00Z", completed_at: null };
    const { user } = await signIn(base(META_REAL, [
      (u) => (u.pathname === `/v1/projects/${PID}` ? { body: { project_id: PID, title: XSS, status: "active", active_plan_version: 1, coverage: { papers: {}, claims: {} }, stopping } } : undefined),
      (u) => (u.pathname.endsWith("/plan-versions") ? { body: { versions: [] } } : undefined),
      (u) => (u.pathname.endsWith("/eligibility") ? { body: { eligible: false, reason_code: "daily_cap", reason: "daily cap reached: 3 of 3", checks: [], local_default: true, would_resume: false, schedule_key: null } } : undefined),
      (u) => (u.pathname.endsWith("/runs/run-1") ? (finished = true, { body: { ...run, status: "committed", tasks: { succeeded: 3 } } }) : undefined),
      (u) => (u.pathname.endsWith("/runs") ? { body: { runs: [finished ? { ...run, status: "committed" } : run] } } : undefined), // once the server reports it finished, the list agrees
      (u) => (u.pathname.endsWith("/activity") ? { body: { by_agent: {}, tasks: [], truncated: false } } : undefined),
    ]));
    await open(user);
    await user.click(screen.getByRole("tab", { name: "Runs & activity" }));
    const why = await screen.findByTestId("stopping-met");
    expect(why).toHaveTextContent("A new run is blocked.");
    expect(why).toHaveTextContent("daily cap reached: 3 of 3");
    expect(await screen.findByTestId("schedule-eligibility")).toHaveTextContent("not eligible: daily cap reached: 3 of 3");
    expect(await screen.findByLabelText("Last run")).toHaveTextContent("Run finished");
    expect(screen.queryByLabelText("Live run")).not.toBeInTheDocument();
  });

  it("shows local as the default routing, never displays a stored key, and gates paid approval on explicit confirmation", async () => {
    const A = (provider: string, model_id: string, extra = {}) => ({ provider, model_id, price_in_microusd_per_mtok: 0, price_out_microusd_per_mtok: 0, max_output_tokens: 1500, ...extra });
    const local = { analysis: A("ollama", "qwen2.5:7b"), verification: A("ollama", "qwen2.5:7b"), synthesis: A("ollama", "qwen2.5:7b") };
    const paid = { ...local, synthesis: A("anthropic", "paid-model-1", { price_in_microusd_per_mtok: 1000000, price_out_microusd_per_mtok: 5000000, max_output_tokens: 1000 }) };
    const ver = { version: 1, mode: "hybrid", assignments: paid, paid: true, status: "proposed", proposed_by: "owner", created_at: "2026-12-28T10:00:00Z", decided_by: null, decided_at: null, approved_plan_version: null, approved_budget_microusd: null };
    let providers = [{ name: "ollama", kind: "local", configured: true, key_source: null }, { name: "anthropic", kind: "paid", configured: false, key_source: null as string | null }];
    const SECRET = "sk-test-NOT-A-REAL-KEY-0123456789abcdef";
    const decisions: unknown[] = [];
    const { user, calls } = await signIn(base(META_REAL, [
      (u) => (u.pathname === `/v1/projects/${PID}` ? { body: { project_id: PID, title: "T", status: "active", active_plan_version: 1, coverage: { papers: {}, claims: {} }, stopping: null } } : undefined),
      (u) => (u.pathname.endsWith("/plan-versions") ? { body: { versions: [] } } : undefined),
      (u, init) => (u.pathname === "/v1/providers/anthropic/key" ? (init.method === "PUT" ? (providers[1] = { ...providers[1], configured: true, key_source: "stored" }, { body: {} }) : { body: {} }) : undefined),
      (u, init) => (u.pathname.endsWith("/routing/1/decision") ? (decisions.push(JSON.parse(String(init.body))), { body: { decision: "approved" } }) : undefined),
      (u) => (u.pathname.endsWith("/routing") ? { body: { effective: "local", is_default: true, active: null, versions: [ver], default_assignments: local, agents: Object.keys(local),
        plan_version: 1, plan_budget_microusd: 1000000, approval_current: null, providers, can_manage_keys: true, disclosures: ["No automatic fallback: nothing switches provider."] } } : undefined),
    ]));
    await open(user);
    await user.click(screen.getByRole("tab", { name: "Models" }));
    expect(await screen.findByTestId("effective-mode")).toHaveTextContent("local");
    expect(screen.getByText(/default: local Ollama, \$0/)).toBeInTheDocument();
    expect(screen.getByTestId("disclosures")).toHaveTextContent("No automatic fallback");
    // key entry: masked, cleared after saving, never rendered back
    const key = await screen.findByLabelText("anthropic API key");
    expect(key).toHaveAttribute("type", "password");
    await user.type(key, SECRET);
    await user.click(screen.getByRole("button", { name: "Save key" }));
    await waitFor(() => expect(key).toHaveValue(""));
    expect(document.body.textContent).not.toContain(SECRET);
    expect(calls.some((c) => c.url.pathname === "/v1/providers/anthropic/key" && c.init.method === "PUT" && String(c.init.body).includes(SECRET))).toBe(true);
    // paid approval needs the checkbox AND the exact budget
    const card = within(screen.getByLabelText("Routing version 1"));
    expect(card.getByText("uses a paid provider")).toBeInTheDocument();
    const approveBtn = card.getByRole("button", { name: "Approve" });
    expect(approveBtn).toBeDisabled();
    await user.click(card.getByRole("checkbox"));
    expect(approveBtn).toBeDisabled();
    await user.type(card.getByLabelText("Confirm budget"), "999");
    expect(approveBtn).toBeDisabled();
    await user.clear(card.getByLabelText("Confirm budget"));
    await user.type(card.getByLabelText("Confirm budget"), "1000000");
    expect(approveBtn).toBeEnabled();
    await user.click(approveBtn);
    await waitFor(() => expect(decisions).toEqual([{ approve: true, confirm_paid: true, confirm_budget_microusd: 1000000 }]));
  });

  it("separates background and unclassified claims from findings and shows the reported context", async () => {
    const basis = (id: string, type: string, ctx: Record<string, string | null>) => ({ claim_id: id, claim_type: type, quote: `quote ${id}`, context: ctx, quantities: ["8% (accuracy)"], limitations: [`limit ${id}`], uncertainty: "medium" });
    const cite = (id: string) => [{ claim_id: id, verification_id: "v" + id, evidence_id: "e" + id }];
    const { user } = await signIn(base(META_REAL, [
      (u) => (u.pathname.endsWith("/plan-versions") ? { body: { versions: [] } } : undefined),
      (u) => (u.pathname.endsWith("/reports/latest") ? { body: { report_id: "r1aaaaaa", run_id: "r2bbbbbb", status: "partial", stale: false, markdown: null, disclosures: DISCLOSURES, statements: [
        { kind: "finding", text: "PEAR improves accuracy", citations: cite("a"), basis: [basis("a", "empirical_finding", { dataset: "SyntheticMath", locator: "abstract" })] },
        { kind: "background", text: "Debate improves reliability", citations: cite("b"), basis: [basis("b", "background", {})] },
        { kind: "unclassified_claim", text: "Old claim", citations: cite("c"), basis: [basis("c", "unclassified", {})] }] } } : undefined),
    ]));
    await open(user);
    await user.click(screen.getByRole("tab", { name: "Report" }));
    const findings = await screen.findByRole("region", { name: /Findings \(results/ });
    expect(within(findings).getByText("PEAR improves accuracy")).toBeInTheDocument();
    expect(within(findings).queryByText("Debate improves reliability")).toBeNull();
    expect(within(screen.getByRole("region", { name: /Background and method/ })).getByText("Debate improves reliability")).toBeInTheDocument();
    expect(within(screen.getByRole("region", { name: /Unclassified claims/ })).getByText("Old claim")).toBeInTheDocument();
    expect(within(findings).getByText(/dataset=SyntheticMath; locator=abstract/)).toBeInTheDocument();
    expect(within(findings).getByText(/\u201cquote a\u201d/)).toBeInTheDocument();
    expect(within(findings).getByText(/Quantities: 8% \(accuracy\)/)).toBeInTheDocument();
    expect(within(screen.getByRole("region", { name: /Background and method/ })).getByText(/none reported in the extracted claim/)).toBeInTheDocument();
  });
});
