import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "../App";
import { META_REAL, fakeFetch, type Route } from "./helpers";

const PID = "33333333-3333-3333-3333-333333333333";
const proj = { project_id: PID, title: "Lab study", status: "ACTIVE", active_plan_version: 1, created_at: "2026-12-28T10:00:00Z" };
const T = (agent: string, status: string, m?: string) => ({ task_id: crypto.randomUUID(), run_id: PID, agent, task_type: `${agent}_task`, status, retry_count: 0, max_retries: 2, model_call: !!m, model_id: m ?? null, input_tokens: m ? 100 : null, output_tokens: m ? 40 : null, latency_ms: null, actual_microusd: 0, usage_state: null });
function activity(tasks: ReturnType<typeof T>[]) {
  const by: Record<string, Record<string, number>> = {};
  for (const t of tasks) { by[t.agent] ??= {}; by[t.agent][t.status] = (by[t.agent][t.status] ?? 0) + 1; }
  return { by_agent: by, tasks, truncated: false };
}
async function openLab(tasks: ReturnType<typeof T>[]) {
  const routes: Route[] = [
    (u) => (u.pathname === "/v1/meta" ? { body: META_REAL } : undefined),
    (u) => (u.pathname === "/v1/projects" ? { body: { projects: [proj] } } : undefined),
    (u) => (u.pathname === `/v1/projects/${PID}` ? { body: { ...proj, coverage: { papers: {}, claims: {} }, stopping: null } } : undefined),
    (u) => (u.pathname.endsWith("/activity") ? { body: activity(tasks) } : undefined),
  ];
  vi.stubGlobal("fetch", fakeFetch(routes).impl);
  const user = userEvent.setup();
  render(<App />);
  await user.type(screen.getByLabelText(/access token/i), "tok-abc");
  await user.click(screen.getByRole("button", { name: /connect/i }));
  await user.click(await screen.findByRole("button", { name: /Lab study/ }));
  await user.click(await screen.findByRole("tab", { name: "Live lab" }));
  await screen.findByText(/agent\(s\) working/);
  return user;
}
const station = (id: string) => document.querySelector(`.station[data-agent=${id}]`)!;
afterEach(() => { vi.unstubAllGlobals(); window.localStorage.clear(); delete document.documentElement.dataset.theme; });

describe("live research lab", () => {
  it("stays quiet when the server recorded no tasks: no animation props, no moving documents", async () => {
    await openLab([]);
    expect(screen.getByText(/No agent has run in this project yet/)).toBeInTheDocument();
    expect(document.querySelectorAll(".station").length).toBe(9);
    expect([...document.querySelectorAll(".station")].every((s) => s.getAttribute("data-state") === "idle")).toBe(true);
    expect(document.querySelectorAll(".doc, .act, .alert, .okb, .inbox").length).toBe(0);
    expect(document.querySelector('.route[data-live="true"]')).toBeNull();
  });

  it("animates only what the server reports: running, queued, finished, failed and document hand-offs", async () => {
    await openLab([T("research", "succeeded"), T("analysis", "succeeded", "qwen"), T("analysis", "running", "qwen"), T("verification", "queued"), T("verification", "queued"), T("critic", "failed", "qwen")]);
    expect(station("analysis").getAttribute("data-state")).toBe("working");
    expect(station("analysis").querySelector(".act")).not.toBeNull();
    expect(station("analysis").querySelector(".walker")).not.toBeNull();      // running + finished upstream work: fetches it
    expect(station("research").querySelector(".act, .walker")).toBeNull();     // finished only: nothing plays
    expect(station("verification").getAttribute("data-state")).toBe("queued");
    expect(station("verification").querySelectorAll(".inbox .sheet").length).toBe(2);
    expect(station("critic").querySelector(".alert")).not.toBeNull();
    expect(station("synthesis").querySelector(".act, .okb, .alert, .inbox")).toBeNull(); // no tasks: nothing invented
    const live = [...document.querySelectorAll(".route")].map((r) => r.getAttribute("data-live"));
    expect(live).toEqual(["true", "true", "false", "false", "false", "false", "false", "false"]); // research→analysis, analysis→verification only
    expect(document.querySelectorAll(".route[data-live=true] .doc").length).toBe(4);
    expect(screen.getByText(/agent\(s\) working/).textContent).toMatch(/1 agent\(s\) working · 2 task\(s\) waiting · 1 need attention/);
  });

  it("opens an agent's task, model, tokens and history on click", async () => {
    const user = await openLab([T("analysis", "succeeded", "qwen"), T("analysis", "running", "qwen")]);
    await user.click(screen.getByRole("button", { name: /^Reader: Working/ }));
    const p = within(screen.getByRole("complementary", { name: "Reader details" }));
    expect(p.getByText("Working")).toBeInTheDocument();
    expect(p.getAllByText("analysis_task").length).toBe(3); // current task + two history rows
    expect(p.getAllByText("qwen").length).toBeGreaterThan(0);
    expect(p.getByText("200 / 80")).toBeInTheDocument();
    expect(p.getByRole("list", { name: "Task history" })).toBeInTheDocument();
    await user.click(p.getByRole("button", { name: /Close Reader/ }));
    expect(screen.queryByRole("complementary", { name: "Reader details" })).toBeNull();
  });

  it("can pause animation, remembers it, and offers the traditional dashboard view", async () => {
    const user = await openLab([T("analysis", "running", "qwen")]);
    const lab = document.querySelector(".lab")!;
    expect(lab.classList.contains("paused")).toBe(false);
    await user.click(screen.getByRole("button", { name: "Pause animation" }));
    expect(lab.classList.contains("paused")).toBe(true);
    expect(screen.getByRole("button", { name: "Play animation" })).toHaveAttribute("aria-pressed", "true");
    expect(window.localStorage.getItem("rm-labpause")).toBe("1");
    await user.click(screen.getByRole("button", { name: "Dashboard" }));
    expect(document.querySelector(".labsvg")).toBeNull();
    expect(screen.getByRole("list", { name: "Research pipeline" })).toBeInTheDocument();
    expect(screen.getByRole("list", { name: "Task history" })).toBeInTheDocument();
  });
});
