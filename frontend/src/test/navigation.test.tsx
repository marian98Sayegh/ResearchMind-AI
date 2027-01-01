import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "../App";
import { META_REAL, fakeFetch, type Route } from "./helpers";
import { parseWs, wsHref } from "../lib/workspace";

const PID = "22222222-2222-2222-2222-222222222222";
const proj = { project_id: PID, title: "Debate study", status: "ACTIVE", active_plan_version: 1, created_at: "2026-12-28T10:00:00Z" };
const status = { ...proj, coverage: { papers: {}, claims: {} }, stopping: null };
const routes: Route[] = [
  (u) => (u.pathname === "/v1/meta" ? { body: META_REAL } : undefined),
  (u) => (u.pathname === "/v1/projects" ? { body: { projects: [proj] } } : undefined),
  (u) => (u.pathname === `/v1/projects/${PID}` ? { body: status } : undefined),
  (u) => (u.pathname === "/v1/projects/nope" ? { status: 404, body: { detail: "not found" } } : undefined),
];
async function signIn() {
  vi.stubGlobal("fetch", fakeFetch(routes).impl);
  const user = userEvent.setup();
  render(<App />);
  await user.type(screen.getByLabelText(/access token/i), "secret-token-xyz");
  await user.click(screen.getByRole("button", { name: /connect/i }));
  await screen.findByRole("navigation", { name: "Projects" });
  return user;
}
const back = () => act(async () => { window.history.back(); await new Promise((r) => setTimeout(r, 60)); });
afterEach(() => { vi.unstubAllGlobals(); window.localStorage.clear(); });

describe("workspace routes", () => {
  it("parses and builds project and tab URLs, ignoring anything odd", () => {
    expect(parseWs("#/projects")).toEqual({ projectId: null, tab: "overview" });
    expect(parseWs(`#/projects/${PID}`)).toEqual({ projectId: PID, tab: "overview" });
    expect(parseWs(`#/projects/${PID}/report`)).toEqual({ projectId: PID, tab: "report" });
    expect(parseWs(`#/projects/${PID}/nonsense`).tab).toBe("overview");
    expect(parseWs("#/projects/<script>").projectId).toBeNull();
    expect(wsHref(PID, "runs")).toBe(`#/projects/${PID}/runs`);
    expect(wsHref(null)).toBe("#/projects");
  });
});

describe("navigation", () => {
  it("opens a project at its own URL with a Back button and breadcrumbs, and Back returns to the list", async () => {
    const user = await signIn();
    await user.click(screen.getByRole("button", { name: /Debate study/ }));
    expect(await screen.findByRole("navigation", { name: "Breadcrumb" })).toHaveTextContent("My projects");
    expect(window.location.hash).toBe(`#/projects/${PID}`);
    expect(screen.getAllByRole("button", { name: /Debate study/ })[0]).toHaveAttribute("aria-current", "page");
    await user.click(screen.getByRole("button", { name: "Back" }));
    await waitFor(() => expect(screen.queryByRole("navigation", { name: "Breadcrumb" })).not.toBeInTheDocument());
    expect(window.location.hash).toBe("#/projects");
  });

  it("keeps tabs in the URL without adding history steps; browser Back and Forward follow projects", async () => {
    const user = await signIn();
    await user.click(screen.getByRole("button", { name: /Debate study/ }));
    await screen.findByRole("navigation", { name: "Breadcrumb" });
    await user.click(screen.getByRole("tab", { name: "Report" }));
    expect(window.location.hash).toBe(`#/projects/${PID}/report`);
    expect(screen.getByRole("navigation", { name: "Breadcrumb" })).toHaveTextContent("Report");
    await back(); // one step back leaves the project (the tab change replaced its entry)
    await waitFor(() => expect(window.location.hash).not.toContain(PID));
    await act(async () => { window.history.forward(); await new Promise((r) => setTimeout(r, 60)); });
    expect(await screen.findByRole("tab", { name: "Report", selected: true })).toBeInTheDocument();
  });

  it("opens a nested URL directly and uses a sensible fallback for Back", async () => {
    window.history.replaceState(null, "", `#/projects/${PID}/plan`);
    const user = await signIn(); // a deep link survives sign-in
    expect(await screen.findByRole("tab", { name: "Plan", selected: true })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Back" })); // no in-app history: goes to My projects, not out of the app
    await waitFor(() => expect(window.location.hash).toBe("#/projects"));
    expect(screen.queryByRole("tab", { name: "Plan" })).not.toBeInTheDocument();
  });

  it("explains an unknown project instead of showing a blank page", async () => {
    window.history.replaceState(null, "", "#/projects/nope");
    await signIn();
    expect(await screen.findByText(/does not exist or is not yours/i)).toBeInTheDocument();
  });

  it("opens and closes the mobile drawer by button, Escape and selection", async () => {
    const user = await signIn();
    await user.click(screen.getByRole("button", { name: "Open navigation" }));
    expect(screen.getByRole("button", { name: "Open navigation" })).toHaveAttribute("aria-expanded", "true");
    await user.click(screen.getByRole("button", { name: "Close navigation" }));
    expect(screen.getByRole("button", { name: "Open navigation" })).toHaveAttribute("aria-expanded", "false");
    await user.click(screen.getByRole("button", { name: "Open navigation" }));
    await user.keyboard("{Escape}");
    expect(screen.getByRole("button", { name: "Open navigation" })).toHaveAttribute("aria-expanded", "false");
  });
});
