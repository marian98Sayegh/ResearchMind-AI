import { useCallback, useEffect, useState } from "react";
import { ApiClient } from "./api/client";
import type { AuthUser, Meta } from "./api/types";
import { Banner, Empty } from "./components/ui";
import { IconMenu, Logo } from "./components/icons";
import { AccountPanel } from "./components/account";
import { useTheme, type ThemeChoice } from "./lib/theme";
import { ACCOUNT_URL, hint, publicDemo } from "./lib/config";
import { CapsContext } from "./lib/caps";
import { Login } from "./pages/Login";
import { ResetPasswordPage, VerifyEmailPage } from "./pages/Account";
import { SiteShell } from "./components/site";
import { href, useRoute } from "./lib/route";
import { isWorkspaceHash, navigate, useWorkspaceRoute, wsHref } from "./lib/workspace";
import { Home } from "./pages/site/Home";
import { How } from "./pages/site/How";
import { Agents } from "./pages/site/Agents";
import { About } from "./pages/site/About";
import { ProjectList } from "./pages/Projects";
import { MyProjects } from "./pages/MyProjects";
import { ProjectView } from "./pages/ProjectView";

const THEMES: [ThemeChoice, string][] = [["system", "Auto"], ["light", "Light"], ["dark", "Dark"]];

interface Signed { client: ApiClient; meta: Meta; user: AuthUser | null; demo?: boolean }

export function App() {
  // The client (with its CSRF token or API token) is React state: tab memory only. The session cookie itself is HttpOnly: scripts cannot read it.
  const [session, setSession] = useState<Signed | null>(null);
  const ws = useWorkspaceRoute();
  const selected = ws.projectId;
  const [drawer, setDrawer] = useState(false);
  const [expired, setExpired] = useState(false);
  // Only a browser that signed in before asks the server about its cookie; a first-time visitor's public pages make no network call at all.
  const [restoring, setRestoring] = useState(hint.get());
  // Public pages come first (hash routes, no network). Sign-in stays exactly as before.
  const entered = (() => { try { return window.sessionStorage.getItem("rm-entered") === "1"; } catch { return false; } })();
  const [route] = useRoute(entered ? "login" : "home");
  const theme = useTheme();
  useEffect(() => {
    if (!drawer) return;
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setDrawer(false); };
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [drawer]);

  const [demoError, setDemoError] = useState<string | null>(null);
  // "Explore Demo": an anonymous, read-only visit to the synthetic demo project. It needs no account; the server itself refuses every write from it.
  useEffect(() => {
    if (!publicDemo() || route !== "demo" || session) return;
    let alive = true;
    const client = new ApiClient({ baseUrl: ACCOUNT_URL }).asVisitor();
    (async () => {
      const meta = await client.meta();
      const first = meta.demo_available ? (await client.projects()).projects[0] : undefined;
      if (!alive) return;
      if (!first) { setDemoError("The demo project is not available on this server right now."); return; }
      setSession({ client, meta, user: null, demo: true });
      navigate(wsHref(first.project_id), { replace: true });
    })().catch(() => { if (alive) setDemoError("The demo server could not be reached. It may be waking up: wait a minute and try again."); });
    return () => { alive = false; };
  }, [route, session]);

  const dropSession = useCallback(() => { setSession(null); setDrawer(false); }, []);
  const onUnauthorized = useCallback(() => { hint.clear(); dropSession(); setExpired(true); window.location.hash = "#/login"; }, [dropSession]);

  useEffect(() => {
    if (!restoring) return;
    let alive = true;
    const base = new ApiClient({ baseUrl: ACCOUNT_URL });
    base.sessionInfo().then(async (s) => {
      if (s.authenticated && s.user && s.csrf_token) {
        const client = base.withSession(s.csrf_token, onUnauthorized);
        const meta = await client.meta();
        if (alive) setSession({ client, meta, user: s.user });
      } else hint.clear();
    }).catch(() => { /* server unreachable: stay on the public pages; the hint stays so the next load tries again */ }).finally(() => { if (alive) setRestoring(false); });
    return () => { alive = false; };
  }, [restoring, onUnauthorized]);

  const signedIn = (client: ApiClient, meta: Meta, user: AuthUser | null) => {
    if (user) hint.set();
    setExpired(false);
    if (!isWorkspaceHash(window.location.hash)) navigate("#/projects", { replace: true }); // keep a deep link the user came in with
    setSession({ client: user ? client.onSessionLost(onUnauthorized) : client, meta, user });
  };
  async function signOut(client: ApiClient) {
    await client.endSession();
    hint.clear();
    dropSession();
    window.location.hash = "#/login";
  }

  if (!session) {
    return (
      <SiteShell route={route}>
        {restoring ? <div className="login-wrap"><p role="status" aria-busy="true" className="muted">Restoring your session…</p></div> : <>
          {route === "home" && <Home />}{route === "how" && <How />}{route === "agents" && <Agents />}{route === "about" && <About />}
          {(route === "login" || route === "register") && <Login key={route} initial={route === "register" ? "register" : "signin"} expired={expired} onSignedIn={signedIn} />}
          {route === "verify" && <VerifyEmailPage />}{route === "reset" && <ResetPasswordPage />}
          {route === "demo" && (
            <div className="login-wrap" data-testid="demo-loading">
              {demoError ? <><p role="alert" className="error-note">{demoError}</p><p><a href={href("home")}>Back to the home page</a> · <a href={href("login")}>Sign in</a></p></>
                : <p role="status" aria-busy="true" className="muted">Opening the demo project…</p>}
            </div>
          )}
        </>}
      </SiteShell>
    );
  }
  const { client, meta, user } = session;
  const caps = { readOnly: session.demo === true, research: meta.research_enabled !== false };
  const leaveDemo = () => { dropSession(); window.location.hash = href("home"); };
  const pick = (id: string | null) => { navigate(wsHref(id)); setDrawer(false); };
  return (
    <CapsContext.Provider value={caps}>
    <div className="shell">
      <a className="skip" href="#main">Skip to content</a>
      <div className="mobilebar">
        <button className="ghost" aria-label="Open navigation" aria-expanded={drawer} aria-controls="sidebar" onClick={() => setDrawer(!drawer)}><IconMenu /></button>
        <Logo size={22} /><strong>ResearchMind</strong>
      </div>
      <div className={`scrim ${drawer ? "open" : ""}`} onClick={() => setDrawer(false)} aria-hidden="true" />
      <aside id="sidebar" className={`sidebar ${drawer ? "open" : ""}`}>
        <div className="brand"><Logo /><span>ResearchMind</span><button className="ghost drawer-close" aria-label="Close navigation" onClick={() => setDrawer(false)}>✕</button></div>
        {user && <button className={`proj homeproj ${selected === null ? "on" : ""}`} aria-current={selected === null ? "page" : undefined} onClick={() => pick(null)}>My projects</button>}
        <ProjectList client={client} selected={selected} onSelect={pick} />
        <div className="side-foot">
          {user && <AccountPanel client={client} user={user} onSignedOut={() => void signOut(client)} />}
          <div className="theme" role="group" aria-label="Theme">
            {THEMES.map(([v, l]) => <button key={v} aria-pressed={theme.choice === v} onClick={() => theme.set(v)}>{l}</button>)}
          </div>
          {session.demo
            ? <><a className="btnlink" href={href("register")} onClick={dropSession}>Create a free account</a><a className="btnlink ghost" href={href("login")} onClick={dropSession}>Sign in</a><button onClick={leaveDemo}>Leave demo</button></>
            : <button onClick={() => void signOut(client)}>Sign out</button>}
        </div>
      </aside>
      <div className="content">
        <Banner mode={meta.mode} label={meta.label} localOnly={meta.local_only} />
        {session.demo && (
          <div className="callout info demo-explainer" role="note" data-testid="demo-explainer">
            <strong>You are exploring a read-only demo.</strong> Every paper, claim and number here is synthetic: invented text that shows how the nine agents work, with no real research behind it.
            Live research is switched off on this server. <a href={href("how")}>How it works</a> · <a href={href("agents")}>Meet the agents</a> · <a href={href("register")} onClick={dropSession}>Create a free account</a>
          </div>
        )}
        <main id="main">
          {selected ? <ProjectView key={selected} client={client} projectId={selected} tab={ws.tab} />
            : user ? <MyProjects client={client} user={user} onOpen={pick} />
            : <Empty>Select a project from the sidebar, or create a new one.</Empty>}
        </main>
      </div>
    </div>
    </CapsContext.Provider>
  );
}
