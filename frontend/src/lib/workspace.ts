import { useMemo, useSyncExternalStore } from "react";

/** Workspace routes live in the URL fragment, like the public pages: `#/projects` (My projects) and `#/projects/<id>/<tab>`.
 *  That gives deep links, browser Back and Forward, and reload-in-place, with no server routes and no network. */
export const TABS = [
  ["overview", "Overview"], ["live-lab", "Live lab"], ["plan", "Plan"], ["runs", "Runs & activity"],
  ["report", "Report"], ["contradictions", "Contradictions"], ["metrics", "Metrics"], ["models", "Models"],
] as const;
export type TabSlug = (typeof TABS)[number][0];
export const tabLabel = (s: TabSlug) => TABS.find(([k]) => k === s)![1];
export const tabSlug = (label: string): TabSlug => (TABS.find(([, l]) => l === label)?.[0] ?? "overview");

export interface WsRoute { projectId: string | null; tab: TabSlug }

export function parseWs(hash: string): WsRoute {
  const m = /^#\/projects\/([\w-]{1,80})(?:\/([\w-]+))?\/?(?:\?.*)?$/.exec(hash);
  if (!m) return { projectId: null, tab: "overview" };
  const tab = TABS.some(([k]) => k === m[2]) ? (m[2] as TabSlug) : "overview";
  return { projectId: m[1], tab };
}
export const wsHref = (projectId: string | null, tab: TabSlug = "overview") => (projectId ? `#/projects/${projectId}${tab === "overview" ? "" : `/${tab}`}` : "#/projects");
export const isWorkspaceHash = (hash: string) => hash === "#/projects" || hash.startsWith("#/projects/");

/** `rm` counts in-app history entries we created, so Back can tell "came from inside the app" from "opened this URL directly". */
interface NavState { rm?: number }
const depth = () => ((window.history.state as NavState | null)?.rm ?? 0);

export function navigate(hash: string, opts: { replace?: boolean } = {}) {
  try {
    const state: NavState = { rm: opts.replace ? depth() : depth() + 1 };
    if (opts.replace) window.history.replaceState(state, "", hash); else window.history.pushState(state, "", hash);
    window.dispatchEvent(new Event("rm-nav"));
    window.scrollTo?.(0, 0);
  } catch { window.location.hash = hash; }
}

/** Back goes to the previous in-app screen; a page opened directly has none, so it goes to `fallback` instead of leaving the app. */
export function goBack(fallback = "#/projects") {
  if (depth() > 0) window.history.back(); else navigate(fallback, { replace: true });
}

function subscribe(cb: () => void) {
  window.addEventListener("hashchange", cb); window.addEventListener("popstate", cb); window.addEventListener("rm-nav", cb);
  return () => { window.removeEventListener("hashchange", cb); window.removeEventListener("popstate", cb); window.removeEventListener("rm-nav", cb); };
}
export function useWorkspaceRoute(): WsRoute {
  const hash = useSyncExternalStore(subscribe, () => window.location.hash, () => "");
  return useMemo(() => parseWs(hash), [hash]);
}
