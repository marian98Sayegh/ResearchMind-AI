/** Where the account (cookie) API lives. A session cookie is scoped to a host, not a port, so the dashboard and the API must share a host name:
 *  the dev dashboard is served from localhost, so this defaults to localhost too (127.0.0.1 would be a different site and the cookie would not travel). */
const ENV = (import.meta as unknown as { env?: Record<string, string> }).env;
/** VITE_SAME_ORIGIN=1 (hosted build): call the API on the page's own origin ("/v1/..."), which the host forwards to the API. The session cookie is then first-party. */
export const ACCOUNT_URL: string = ENV?.VITE_SAME_ORIGIN === "1" ? "" : (ENV?.VITE_API_URL ?? "http://localhost:8767");

/** A non-secret hint that this browser had a session, so the app asks the server about it on load. Without it, public pages make no network call at all. */
const HINT = "rm-had-session";
export const hint = {
  get: () => { try { return window.localStorage.getItem(HINT) === "1"; } catch { return false; } },
  set: () => { try { window.localStorage.setItem(HINT, "1"); } catch { /* ignore */ } },
  clear: () => { try { window.localStorage.removeItem(HINT); } catch { /* ignore */ } },
};

/** Build-time switch for the hosted public demo (VITE_PUBLIC_DEMO=1): shows "Explore Demo" on the landing page. Read at call time so tests can set it. */
let forced: boolean | null = null;
export const forcePublicDemo = (v: boolean | null) => { forced = v; }; // tests only: the build flag is fixed at build time
export const publicDemo = (): boolean => forced ?? (import.meta as unknown as { env?: Record<string, string> }).env?.VITE_PUBLIC_DEMO === "1";
