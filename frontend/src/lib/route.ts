import { useEffect, useState } from "react";

export type Route = "home" | "how" | "agents" | "about" | "login" | "register" | "verify" | "reset" | "demo";
const PATHS: Record<Route, string> = { home: "#/", how: "#/how", agents: "#/agents", about: "#/about", login: "#/login", register: "#/register", verify: "#/verify-email", reset: "#/reset", demo: "#/demo" };
export const href = (r: Route) => PATHS[r];

const NAMES: Record<string, Route> = { how: "how", agents: "agents", about: "about", login: "login", register: "register", "verify-email": "verify", reset: "reset", demo: "demo" };

/** Hash routing keeps the public pages static: no server routes, no network, and the workspace itself is untouched. A query part (`?token=...`) is ignored here. */
export function parse(hash: string): Route | null {
  const h = hash.replace(/^#\/?/, "").split("?")[0].replace(/\/$/, "");
  if (h === "") return hash === "" ? null : "home";
  if (h === "projects" || h.startsWith("projects/")) return "login"; // a workspace deep link needs a session: sign in first, then it opens
  return NAMES[h] ?? "home";
}

/** The one-time token in an e-mailed link (`#/verify-email?token=...`). It lives in the URL FRAGMENT, which browsers never send to any server. */
export function hashToken(hash: string = window.location.hash): string | null {
  const q = hash.split("?")[1] ?? "";
  const t = new URLSearchParams(q).get("token");
  return t && /^[A-Za-z0-9_-]{20,200}$/.test(t) ? t : null;
}

/** Remove the token from the address bar and history entry once it has been read, so it is not left behind in the URL. */
export function scrubHashToken(route: Route) {
  try { window.history.replaceState(null, "", window.location.pathname + window.location.search + PATHS[route]); } catch { /* ignore */ }
}

export function useRoute(fallback: Route): [Route, (r: Route) => void] {
  const [hash, setHash] = useState(() => window.location.hash);
  useEffect(() => {
    const on = () => { setHash(window.location.hash); window.scrollTo?.(0, 0); };
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return [parse(hash) ?? fallback, (r) => { window.location.hash = PATHS[r]; }];
}
