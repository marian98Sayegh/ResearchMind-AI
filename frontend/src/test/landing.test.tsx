import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "../App";

const fetchSpy = vi.fn(() => Promise.reject(new Error("the public pages must not call the API")));
beforeEach(() => { window.sessionStorage.removeItem("rm-entered"); window.location.hash = ""; vi.stubGlobal("fetch", fetchSpy); fetchSpy.mockClear(); });
afterEach(() => { vi.unstubAllGlobals(); window.localStorage.clear(); window.location.hash = ""; delete document.documentElement.dataset.theme; });
const go = async (hash: string) => { window.location.hash = hash; await screen.findByRole("navigation", { name: "Main" }); };

describe("public site", () => {
  it("Home: headline, short description, one scene, one Launch Workspace button; no network", () => {
    render(<App />);
    expect(screen.getByRole("heading", { level: 1, name: "Your Intelligent Research Team, Working Around the Clock." })).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: "Launch Workspace" }).length).toBe(3); // top bar, hero, closing line
    expect(document.querySelectorAll(".labsvg2 .person").length).toBe(9);
    expect(screen.getByText(/Illustration of the team's roles, not a live project/)).toBeInTheDocument();
    expect(screen.queryByLabelText(/access token/i)).toBeNull();
    expect(document.querySelectorAll(".card, .tag").length).toBe(0); // calm: no card or badge clutter
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("has one consistent top bar linking Home, How it works, Meet the agents, About and Login", async () => {
    render(<App />);
    const nav = within(screen.getByRole("navigation", { name: "Main" }));
    expect(nav.getAllByRole("link").map((a) => a.textContent)).toEqual(["Home", "How it works", "Meet the agents", "About", "Login"]);
    expect(nav.getByRole("link", { name: "Home" })).toHaveAttribute("aria-current", "page");
    for (const [hash, h1] of [["#/how", "How it works"], ["#/agents", "Meet the agents"], ["#/about", "About ResearchMind"]]) {
      await go(hash);
      expect(await screen.findByRole("heading", { level: 1, name: h1 })).toBeInTheDocument();
      expect(screen.getByRole("navigation", { name: "Main" })).toBeInTheDocument();
    }
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("detail lives on its own page: nine agent profiles, five steps, honest limits and model modes", async () => {
    render(<App />);
    await go("#/agents");
    expect(document.querySelectorAll(".agentlist > li").length).toBe(9);
    await go("#/how");
    expect(document.querySelectorAll(".steps2 > li").length).toBe(5);
    expect(document.querySelectorAll(".stages2 > li").length).toBe(7);
    await go("#/about");
    expect(screen.getByText(/analysis uses titles and abstracts today/)).toBeInTheDocument();
    expect(screen.getByText(/labeled benchmark is still too small/)).toBeInTheDocument();
    expect(screen.getByText(/tested with mock providers only/)).toBeInTheDocument();
    for (const m of ["Local", "Cloud", "Hybrid"]) expect(screen.getByText(m, { selector: "dt" })).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/\d+(\.\d+)?\s?%/); // no invented percentages or accuracy claims
  });

  describe("single autoplay timeline", () => {
    const advance = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
    const ch = () => document.querySelector(".labsvg2")!.getAttribute("data-ch");
    const home = () => document.querySelector(".home")!;
    beforeEach(() => { vi.useFakeTimers({ toFake: ["requestAnimationFrame", "cancelAnimationFrame", "performance", "setTimeout", "clearTimeout"] }); });
    afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

    it("starts by itself, walks every chapter with the stage indicator in step, and loops twice with no clicks", async () => {
      vi.stubGlobal("fetch", fetchSpy);
      render(<App />);
      expect(ch()).toBe("0");
      const seen: string[] = [];
      for (let t = 0; t < 2 * 40300 + 3000; t += 500) {
        await advance(500);
        const c = ch()!;
        if (seen[seen.length - 1] !== c) seen.push(c);
        const on = [...document.querySelectorAll(".dots button")].findIndex((b) => b.classList.contains("on")) + 1;
        expect(on).toBe(Number(c)); // indicator, caption and scene all follow the same chapter
      }
      expect(seen.join("")).toBe("012345670123456701"); // every chapter in order, then a smooth loop back to the start
      expect(Number(home().getAttribute("data-cycle"))).toBe(2);
      expect(fetchSpy).not.toHaveBeenCalled();
    });

    it("Pause freezes, Play resumes from the same place, Replay restarts", async () => {
      render(<App />);
      await advance(1800 + 5500 + 1000); // inside chapter 2
      expect(ch()).toBe("2");
      fireEvent.click(screen.getByRole("button", { name: "Pause animation" }));
      expect(home().classList.contains("paused")).toBe(true);
      await advance(20000);
      expect(ch()).toBe("2"); // frozen
      fireEvent.click(screen.getByRole("button", { name: "Play animation" }));
      await advance(4600); // only ~4.5 s of chapter 2 were left: it continues instead of restarting
      expect(ch()).toBe("3");
      fireEvent.click(screen.getByRole("button", { name: "Replay" }));
      expect(ch()).toBe("0");
      expect(home().getAttribute("data-playing")).toBe("true");
      await advance(2000);
      expect(ch()).toBe("1");
    });

    it("manual chapter selection jumps there and autoplay carries on from it", async () => {
      render(<App />);
      fireEvent.click(screen.getByRole("button", { name: /Chapter 4 of 7: Verification/ }));
      expect(ch()).toBe("4");
      await advance(5600);
      expect(ch()).toBe("5");
    });

    it("stops its frame loop when the page unmounts, and waits for Play with reduced motion", async () => {
      const { unmount } = render(<App />);
      await advance(100);
      unmount();
      expect(vi.getTimerCount()).toBe(0);
      vi.stubGlobal("matchMedia", (q: string) => ({ matches: q.includes("reduce"), media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {}, onchange: null, dispatchEvent: () => false }));
      render(<App />);
      await advance(15000);
      expect(ch()).toBe("0");
      expect(home().getAttribute("data-playing")).toBe("false");
      expect(screen.getByRole("button", { name: "Play animation" })).toBeInTheDocument();
    });
  });

  it("agent hotspots explain a responsibility on focus and click, and the animation can be paused", async () => {
    const user = userEvent.setup();
    render(<App />);
    (document.querySelector(".labsvg2 .person[data-agent=verification]") as SVGElement).focus();
    expect(await screen.findByText(/Failed claims never reach the report/, { selector: ".caption span" })).toBeInTheDocument();
    await user.click(document.querySelector(".labsvg2 .person[data-agent=critic]")!);
    expect(document.querySelector(".caption")).toHaveTextContent(/Challenges weak, over-general/);
    await user.click(screen.getByRole("button", { name: "Pause animation" }));
    expect(document.querySelector(".home")!.classList.contains("paused")).toBe(true);
  });

  it("Launch Workspace opens the unchanged sign-in form inside the same frame", async () => {
    const user = userEvent.setup();
    render(<App />);
    await user.click(screen.getAllByRole("link", { name: "Launch Workspace" })[0]);
    expect(await screen.findByLabelText(/access token/i)).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Main" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Login" })).toHaveAttribute("aria-current", "page");
    expect(document.querySelectorAll("main").length).toBe(1);
  });
});
