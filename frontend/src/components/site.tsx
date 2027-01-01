import type { ReactNode } from "react";
import { Logo } from "./icons";
import { AGENTS } from "./agents";
import { Head, SKIN } from "./lab";
import { href, type Route } from "../lib/route";
import { publicDemo } from "../lib/config";

const LINKS: [Route, string][] = [["home", "Home"], ["how", "How it works"], ["agents", "Meet the agents"], ["about", "About"], ["login", "Login"]];

/** The public pages' frame: one consistent top bar. Always light and warm; the workspace keeps its own light/dark themes. */
export function SiteShell({ route, children }: { route: Route; children: ReactNode }) {
  return (
    <div className="site">
      <a className="skip" href="#site-main">Skip to content</a>
      <header className="site-nav">
        <a className="site-brand" href={href("home")} aria-label="ResearchMind home"><Logo size={28} /><span>ResearchMind</span></a>
        <nav aria-label="Main">
          {LINKS.map(([r, l]) => <a key={r} href={href(r)} aria-current={route === r ? "page" : undefined}>{l}</a>)}
        </nav>
        {publicDemo() && <a className="site-launch site-demo" href={href("demo")}>Explore Demo</a>}
        <a className="site-launch" href={href("login")}>Launch Workspace</a>
      </header>
      <main id="site-main" className={`page page-${route}`}>{children}</main>
      <footer className="site-foot">ResearchMind · Illustrations on these pages are not live research and show no real data.</footer>
    </div>
  );
}

export function Mini({ id }: { id: string }) {
  const i = AGENTS.findIndex((a) => a.id === id), a = AGENTS[i];
  return (
    <svg className="mini" viewBox="-22 -58 44 70" aria-hidden="true">
      <ellipse cy="3" rx="13" ry="4" fill="#000" opacity=".1" />
      <rect x="-8" y="-26" width="16" height="19" rx="6" fill={a.color} /><rect x="-4.5" y="-8" width="3.6" height="9" rx="1.5" fill="#1e293b" /><rect x="0.9" y="-8" width="3.6" height="9" rx="1.5" fill="#1e293b" />
      <Head id={id} skin={SKIN[i]} /><circle cx="-2.6" cy="-34" r="1" fill="#1e293b" /><circle cx="2.6" cy="-34" r="1" fill="#1e293b" /><path d="M-2 -31.2q2 1.8 4 0" stroke="#1e293b" strokeWidth=".9" fill="none" strokeLinecap="round" />
    </svg>
  );
}
