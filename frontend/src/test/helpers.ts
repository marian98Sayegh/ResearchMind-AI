export type Route = (url: URL, init: RequestInit) => { status?: number; body?: unknown; headers?: Record<string, string> } | undefined;

/** A fetch double that records calls. Routes are tried in order. */
export function fakeFetch(routes: Route[]) {
  const calls: { url: URL; init: RequestInit }[] = [];
  const impl = (async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = new URL(String(input));
    calls.push({ url, init });
    for (const r of routes) {
      const out = r(url, init);
      if (out) return new Response(out.status === 204 ? null : JSON.stringify(out.body ?? {}), { status: out.status ?? 200, headers: { "Content-Type": "application/json", ...(out.headers ?? {}) } });
    }
    return new Response(JSON.stringify({ error: "not_found" }), { status: 404 });
  }) as typeof fetch;
  return { impl, calls };
}

export const DISCLOSURES = ["Full-text analysis is deferred.", "Candidate contradictions are flagged for review, not resolved."];
export const META_DEMO = { mode: "fixture_demo", label: "Synthetic fixture data", local_only: true, api_version: "test" };
export const META_REAL = { mode: "local", label: "Local research database", local_only: true, api_version: "test" };
