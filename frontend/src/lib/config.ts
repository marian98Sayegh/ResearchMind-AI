/** Where the account (cookie) API lives. A session cookie is scoped to a host, not a port, so the dashboard and the API must share a host name:
 *  the dev dashboard is served from localhost, so this defaults to localhost too (127.0.0.1 would be a different site and the cookie would not travel). */
export const ACCOUNT_URL: string = ((import.meta as unknown as { env?: Record<string, string> }).env?.VITE_API_URL) ?? "http://localhost:8767";

/** A non-secret hint that this browser had a session, so the app asks the server about it on load. Without it, public pages make no network call at all. */
const HINT = "rm-had-session";
export const hint = {
  get: () => { try { return window.localStorage.getItem(HINT) === "1"; } catch { return false; } },
  set: () => { try { window.localStorage.setItem(HINT, "1"); } catch { /* ignore */ } },
  clear: () => { try { window.localStorage.removeItem(HINT); } catch { /* ignore */ } },
};
