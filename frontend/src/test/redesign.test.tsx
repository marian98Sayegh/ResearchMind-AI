import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "../App";
import { META_REAL, fakeFetch, type Route } from "./helpers";
import { stageState } from "../components/pipeline";

const PID = "22222222-2222-2222-2222-222222222222";
const proj = { project_id: PID, title: "Debate study", status: "ACTIVE", active_plan_version: 1, created_at: "2026-12-28T10:00:00Z" };
const stopping = { target_papers: 3, verified_papers: 2, target_met: false, unfinished: [], runs_needed: false, blocked_by: "daily_cap", reason: "daily cap reached: 3 of 3 paper(s) accepted today (UTC).",
  admission: { accepted_today: 3, daily_cap: 3, open_slots: 1, queued_papers: 17, rejected_papers: 1, timezone: "UTC" }, criteria: ["x"], enforced: ["target_papers"], note: "n" };
const status = { ...proj, coverage: { papers: { analyzed: 3, queued: 17 }, claims: { PASS: 7, FAIL: 4 } }, stopping };
const usage = { models: ["qwen2.5:7b"], provider_calls: 12, input_tokens: 12345, output_tokens: 678, median_latency_ms: 900, actual_microusd: 0 };

function routes(extra: Route[] = []): Route[] {
  return [...extra,
    (u) => (u.pathname === "/v1/meta" ? { body: META_REAL } : undefined),
    (u) => (u.pathname === "/v1/projects" ? { body: { projects: [proj] } } : undefined),
    (u) => (u.pathname === `/v1/projects/${PID}` ? { body: status } : undefined)];
}
async function signIn(r: Route[]) {
  const f = fakeFetch(r);
  vi.stubGlobal("fetch", f.impl);
  const user = userEvent.setup();
  render(<App />);
  await user.type(screen.getByLabelText(/access token/i), "secret-token-xyz");
  await user.click(screen.getByRole("button", { name: /connect/i }));
  await screen.findByRole("navigation", { name: "Projects" });
  return { user, ...f };
}
afterEach(() => { vi.unstubAllGlobals(); window.localStorage.clear(); delete document.documentElement.dataset.theme; });

describe("redesign", () => {
  it("opens a project on an Overview built only from server data, with progress, claim outcomes, tokens and the pipeline", async () => {
    const { user } = await signIn(routes([
      (u) => (u.pathname.endsWith("/activity") ? { body: { by_agent: { research: { succeeded: 1 }, analysis: { succeeded: 3 }, verification: { succeeded: 2, failed: 1 }, synthesis: { running: 1 } }, tasks: [], truncated: false } } : undefined),
      (u) => (u.pathname.endsWith("/metrics") ? { body: { runs: {}, tasks: {}, usage, decisions: {}, critiques: 0, pending_optimization_proposals: 0, latest_evaluation: null, relations: { current_by_type: {}, stale: 0 }, coverage: {}, disclosures: ["d"] } } : undefined),
      (u) => (u.pathname.endsWith("/runs") ? { body: { runs: [{ run_id: "r1", plan_version: 1, status: "committed", trigger_kind: "manual", triggered_at: "2026-12-28T10:00:00Z", completed_at: null }] } } : undefined),
      (u) => (u.pathname.endsWith("/eligibility") ? { body: { eligible: false, reason_code: "daily_cap", reason: "daily cap reached: 3 of 3", checks: [], local_default: true, would_resume: false, schedule_key: null } } : undefined),
    ]));
    await user.click(await screen.findByRole("button", { name: /Debate study/ }));
    const kpis = within(await screen.findByRole("region", { name: "Key metrics" }));
    expect(kpis.getByText("2 / 3")).toBeInTheDocument();
    expect(kpis.getByRole("progressbar", { name: "Verified papers toward target" })).toHaveAttribute("aria-valuenow", "2");
    expect(kpis.getByText("3 / 3")).toBeInTheDocument();
    expect(kpis.getByText("7")).toBeInTheDocument();
    expect(kpis.getByText(/4 rejected/)).toBeInTheDocument();
    expect(await kpis.findByText("12,345 / 678")).toBeInTheDocument();
    expect(screen.getByText(/Next run is blocked/)).toBeInTheDocument();
    const stages = within(await screen.findByRole("list", { name: "Research pipeline" })).getAllByRole("listitem");
    expect(stages.map((s) => s.getAttribute("data-state"))).toEqual(["done", "done", "failed", "idle", "idle", "running", "idle"]);
    expect(await screen.findByText(/Not eligible: daily cap reached/)).toBeInTheDocument();
  });

  it("shows dashes, not invented numbers, when the server has nothing or the calls fail", async () => {
    const { user } = await signIn(routes([(u) => (u.pathname === `/v1/projects/${PID}` ? { body: { ...proj, active_plan_version: null, coverage: { papers: {}, claims: {} }, stopping: null } } : undefined)]));
    await user.click(await screen.findByRole("button", { name: /Debate study/ }));
    const kpis = within(await screen.findByRole("region", { name: "Key metrics" }));
    expect(kpis.getAllByText("—").length).toBeGreaterThanOrEqual(3);
    expect(kpis.queryByRole("progressbar")).toBeNull();
    expect(screen.getByText(/No approved plan yet/)).toBeInTheDocument();
    const items = within(screen.getByRole("list", { name: "Research pipeline" })).getAllByRole("listitem");
    expect(items.every((i) => i.getAttribute("data-state") === "idle")).toBe(true);
  });

  it("classifies pipeline stages from task counts only", () => {
    expect(stageState(["comparison"], {}).state).toBe("idle");
    expect(stageState(["redundancy", "contradiction"], { redundancy: { succeeded: 1 }, contradiction: { queued: 1 } }).state).toBe("running");
    expect(stageState(["critic"], { critic: { succeeded: 2 } }).state).toBe("done");
    expect(stageState(["critic"], { critic: { succeeded: 1, needs_review: 1 } }).state).toBe("failed");
  });

  it("switches and remembers light and dark themes", async () => {
    const { user } = await signIn(routes());
    await user.click(screen.getByRole("button", { name: "Dark" }));
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(screen.getByRole("button", { name: "Dark" })).toHaveAttribute("aria-pressed", "true");
    await user.click(screen.getByRole("button", { name: "Light" }));
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(window.localStorage.getItem("rm-theme")).toBe("light");
    expect(JSON.stringify({ ...window.localStorage })).not.toContain("secret-token-xyz"); // the token is never stored
  });

  it("has a navigation drawer for small screens that reports its state", async () => {
    const { user } = await signIn(routes());
    const toggle = screen.getByRole("button", { name: "Open navigation" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    await user.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    await user.click(await screen.findByRole("button", { name: /Debate study/ }));
    expect(screen.getByRole("button", { name: "Open navigation" })).toHaveAttribute("aria-expanded", "false"); // choosing a project closes the drawer
    expect(screen.getByRole("link", { name: "Skip to content" })).toHaveAttribute("href", "#main");
  });

  it("walks through the project creation steps and sends a $0 local plan only after review", async () => {
    let sent: { title: string; plan: Record<string, unknown> } | null = null;
    const { user } = await signIn(routes([
      (u, init) => (u.pathname === "/v1/projects" && init.method === "POST" ? (sent = JSON.parse(String(init.body)), { body: { project_id: PID, status: "AWAITING_APPROVAL" } }) : undefined),
    ]));
    await user.click(screen.getByRole("button", { name: "New project" }));
    const dlg = within(screen.getByRole("dialog", { name: "New project" }));
    expect(dlg.getByRole("button", { name: "Next" })).toBeDisabled();
    await user.type(dlg.getByLabelText("Title"), "Debate study");
    await user.type(dlg.getByLabelText(/Research question/), "Does debate help?");
    await user.type(dlg.getByLabelText("Scope"), "LLM debate");
    await user.click(dlg.getByRole("button", { name: "Next" }));
    await user.click(dlg.getByRole("button", { name: /Quick pilot/ }));
    expect(dlg.getByLabelText("Target papers")).toHaveValue(5);
    await user.click(dlg.getByRole("button", { name: "Next" }));
    expect(dlg.getByText(/Creating the project does not start research/)).toBeInTheDocument();
    expect(sent).toBeNull(); // nothing is created until the last step
    await user.click(dlg.getByRole("button", { name: "Create" }));
    await waitFor(() => expect(sent).not.toBeNull());
    expect(sent!.title).toBe("Debate study");
    expect(sent!.plan).toMatchObject({ target_papers: 5, daily_cap: 3, budget_microusd: 0, approved_sources: ["openalex"] });
  });

  it("separates verified, rejected and conflicting outcomes in the report", async () => {
    const report = { report_id: "rep-00000001", run_id: "run-00000001", status: "draft", stale: false, markdown: "", disclosures: ["Abstracts only"], statements: [
      { kind: "finding", text: "Debate improves accuracy", citations: [], basis: [] }, { kind: "divergent_finding", text: "Voting worsens accuracy", citations: [], basis: [] }] };
    const { user } = await signIn(routes([(u) => (u.pathname.endsWith("/reports/latest") ? { body: report } : undefined)]));
    await user.click(await screen.findByRole("button", { name: /Debate study/ }));
    await user.click(screen.getByRole("tab", { name: "Report" }));
    const out = within(await screen.findByRole("region", { name: "Claim outcomes" }));
    expect(out.getByText("Verified")).toBeInTheDocument();
    expect(out.getByText(/4$/)).toBeInTheDocument();
    expect(out.getByText(/failed the quote, number or support check; never shown as findings/)).toBeInTheDocument();
    expect(within(screen.getByRole("region", { name: /Findings \(results/ })).getByText("Verified")).toBeInTheDocument();
    expect(within(screen.getByRole("region", { name: /Divergent findings/ })).getByText(/Conflicting/)).toBeInTheDocument();
  });
});
