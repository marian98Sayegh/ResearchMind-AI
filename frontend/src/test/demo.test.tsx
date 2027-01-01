import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "../App";
import { fakeFetch, type Route } from "./helpers";
import { forcePublicDemo } from "../lib/config";

const PID = "33333333-3333-3333-3333-333333333333";
const META = { mode: "public_demo", label: "PUBLIC DEMO: synthetic data; live research is switched off on this server", local_only: false, api_version: "v1", demo_available: true, research_enabled: false };
const proj = { project_id: PID, title: "[FIXTURE DEMO] Majority voting (synthetic data)", status: "ACTIVE", active_plan_version: 1, created_at: "2026-12-28T10:00:00Z" };
const plan = { version: 1, question: "q", scope: "s", approved_sources: ["openalex"], allow_preprints: true, target_papers: 10, daily_cap: 5, max_search_attempts: 3, max_debate_rounds: 2,
  budget_microusd: 0, timezone: "UTC", report_language: "en", stopping_criteria: ["c"], approved_by: null, approved_at: null, state: "pending" };
const routes = (meta = META): Route[] => [
  (u) => (u.pathname === "/v1/meta" ? { body: meta } : undefined),
  (u) => (u.pathname === "/v1/projects" ? { body: { projects: meta.demo_available ? [proj] : [] } } : undefined),
  (u) => (u.pathname === `/v1/projects/${PID}` ? { body: { ...proj, coverage: { papers: {}, claims: {} }, stopping: null } } : undefined),
  (u) => (u.pathname === `/v1/projects/${PID}/plan-versions` ? { body: { versions: [plan] } } : undefined),
  (u) => (u.pathname === `/v1/projects/${PID}/runs` ? { body: { runs: [] } } : undefined),
];
const fresh = () => { window.sessionStorage.removeItem("rm-entered"); window.location.hash = ""; };
beforeEach(fresh);
afterEach(() => { vi.unstubAllGlobals(); forcePublicDemo(null); window.localStorage.clear(); window.location.hash = ""; });

describe("Explore Demo", () => {
  it("is absent from a normal build", () => {
    vi.stubGlobal("fetch", fakeFetch([]).impl);
    render(<App />);
    expect(screen.queryByRole("link", { name: "Explore Demo" })).toBeNull();
  });

  it("appears on the landing page of the hosted build, which still makes no network call", () => {
    forcePublicDemo(true);
    const f = fakeFetch([]);
    vi.stubGlobal("fetch", f.impl);
    render(<App />);
    const links = screen.getAllByRole("link", { name: "Explore Demo" });
    expect(links.length).toBe(3); // top bar, hero, closing line
    expect(links[0]).toHaveAttribute("href", "#/demo");
    expect(screen.getByText(/read-only project made of synthetic data/)).toBeInTheDocument();
    expect(f.calls.length).toBe(0);
  });

  it("opens the synthetic project read-only: labelled, nothing to change, no research button, and only GET requests", async () => {
    forcePublicDemo(true);
    const f = fakeFetch(routes());
    vi.stubGlobal("fetch", f.impl);
    const user = userEvent.setup();
    window.location.hash = "#/demo";
    render(<App />);
    expect(await screen.findByTestId("demo-explainer")).toHaveTextContent(/read-only demo/i);
    await waitFor(() => expect(window.location.hash).toBe(`#/projects/${PID}`));
    expect(screen.getByTestId("mode-banner")).toHaveTextContent("PUBLIC DEMO");
    expect(screen.getByTestId("mode-banner")).not.toHaveTextContent(/local only/i); // a hosted public demo is not "local only"
    expect(screen.queryByRole("button", { name: "New project" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull();
    expect(screen.getAllByRole("link", { name: "Create a free account" }).length).toBeGreaterThan(0);

    await user.click(await screen.findByRole("tab", { name: "Plan" }));
    expect(await screen.findByText(/Stopping criteria/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Reject" })).toBeNull();

    await user.click(screen.getByRole("tab", { name: "Runs & activity" }));
    expect(await screen.findByTestId("research-off")).toHaveTextContent(/switched off/i);
    expect(screen.queryByRole("button", { name: /start run/i })).toBeNull();

    await user.click(screen.getByRole("tab", { name: "Models" }));
    expect(await screen.findByTestId("models-off")).toBeInTheDocument();
    expect(within(screen.getByRole("tabpanel")).queryByRole("button")).toBeNull();

    expect(f.calls.every((c) => (c.init.method ?? "GET") === "GET")).toBe(true);
    expect(f.calls.some((c) => c.url.pathname.includes("/auth/"))).toBe(false);
  });

  it("says so plainly when the server has no demo, instead of failing silently", async () => {
    forcePublicDemo(true);
    vi.stubGlobal("fetch", fakeFetch(routes({ ...META, demo_available: false })).impl);
    window.location.hash = "#/demo";
    render(<App />);
    expect(await screen.findByRole("alert")).toHaveTextContent(/not available/i);
  });
});
