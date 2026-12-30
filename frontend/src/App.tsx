import { useCallback, useEffect, useState } from "react";
import { ApiClient } from "./api/client";
import type { AuthUser, Meta } from "./api/types";
import { Banner, Empty } from "./components/ui";
import { IconMenu, Logo } from "./components/icons";
import { AccountPanel } from "./components/account";
import { useTheme, type ThemeChoice } from "./lib/theme";
import { ACCOUNT_URL, hint } from "./lib/config";
import { Login } from "./pages/Login";
import { ResetPasswordPage, VerifyEmailPage } from "./pages/Account";
import { SiteShell } from "./components/site";
import { useRoute } from "./lib/route";
import { Home } from "./pages/site/Home";
import { How } from "./pages/site/How";
import { Agents } from "./pages/site/Agents";
import { About } from "./pages/site/About";
import { ProjectList } from "./pages/Projects";
import { MyProjects } from "./pages/MyProjects";
import { ProjectView } from "./pages/ProjectView";

const THEMES: [ThemeChoice, string][] = [["system", "Auto"], ["light", "Light"], ["dark", "Dark"]];

interface Signed { client: ApiClient; meta: Meta; user: AuthUser | null }

export function App() {
  // The client (with its CSRF token or API token) is React state: tab memory only. The session cookie itself is HttpOnly: scripts cannot read it.
  const [session, setSession] = useState<Signed | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [drawer, setDrawer] = useState(false);
  const [expired, setExpired] = useState(false);
  // Only a browser that signed in before asks the server about its cookie; a first-time visitor's public pages make no network call at all.
  const [restoring, setRestoring] = useState(hint.get());
  // Public pages come first (hash routes, no network). Sign-in stays exactly as before.
  const entered = (() => { try { return window.sessionStorage.getItem("rm-entered") === "1"; } catch { return false; } })();
  const [route] = useRoute(entered ? "login" : "home");
  const theme = useTheme();

  const dropSession = useCallback(() => { setSession(null); setSelected(null); setDrawer(false); }, []);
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
    setSelected(null);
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
        </>}
      </SiteShell>
    );
  }
  const { client, meta, user } = session;
  const pick = (id: string | null) => { setSelected(id); setDrawer(false); };
  return (
    <div className="shell">
      <a className="skip" href="#main">Skip to content</a>
      <div className="mobilebar">
        <button className="ghost" aria-label="Open navigation" aria-expanded={drawer} aria-controls="sidebar" onClick={() => setDrawer(!drawer)}><IconMenu /></button>
        <Logo size={22} /><strong>ResearchMind</strong>
      </div>
      <div className={`scrim ${drawer ? "open" : ""}`} onClick={() => setDrawer(false)} aria-hidden="true" />
      <aside id="sidebar" className={`sidebar ${drawer ? "open" : ""}`}>
        <div className="brand"><Logo /><span>ResearchMind</span></div>
        {user && <button className={`proj homeproj ${selected === null ? "on" : ""}`} aria-current={selected === null ? "page" : undefined} onClick={() => pick(null)}>My projects</button>}
        <ProjectList client={client} selected={selected} onSelect={pick} />
        <div className="side-foot">
          {user && <AccountPanel client={client} user={user} onSignedOut={() => void signOut(client)} />}
          <div className="theme" role="group" aria-label="Theme">
            {THEMES.map(([v, l]) => <button key={v} aria-pressed={theme.choice === v} onClick={() => theme.set(v)}>{l}</button>)}
          </div>
          <button onClick={() => void signOut(client)}>Sign out</button>
        </div>
      </aside>
      <div className="content">
        <Banner mode={meta.mode} label={meta.label} localOnly={meta.local_only} />
        <main id="main">
          {selected ? <ProjectView key={selected} client={client} projectId={selected} />
            : user ? <MyProjects client={client} user={user} onOpen={pick} />
            : <Empty>Select a project from the sidebar, or create a new one.</Empty>}
        </main>
      </div>
    </div>
  );
}
