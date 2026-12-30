import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { ApiClient, ApiError, CLIENT_ENDPOINTS, newIdempotencyKey, RateLimitedError } from "../api/client";
import { fakeFetch } from "./helpers";

const TOKEN = "tok-secret-123";

describe("ApiClient", () => {
  it("sends the bearer token and never persists it", async () => {
    const setItem = vi.spyOn(Storage.prototype, "setItem");
    const { impl, calls } = fakeFetch([() => ({ body: { projects: [] } })]);
    const c = new ApiClient({ baseUrl: "http://127.0.0.1:8765/", fetchImpl: impl }).withToken(TOKEN);
    await c.projects();
    const h = calls[0].init.headers as Record<string, string>;
    expect(h.Authorization).toBe(`Bearer ${TOKEN}`);
    expect(calls[0].url.toString()).toBe("http://127.0.0.1:8765/v1/projects");
    expect(calls[0].init.credentials).toBe("omit");
    expect(calls[0].url.toString()).not.toContain(TOKEN);
    expect(setItem).not.toHaveBeenCalled();
    expect(JSON.stringify({ ...localStorage })).not.toContain(TOKEN);
    expect(JSON.stringify({ ...sessionStorage })).not.toContain(TOKEN);
    expect(document.cookie).not.toContain(TOKEN);
    expect(JSON.stringify(c)).not.toContain(TOKEN); // private field: not even serializable by accident
  });

  it("refuses authenticated calls without a token and after sign-out", async () => {
    const { impl, calls } = fakeFetch([() => ({ body: {} })]);
    const c = new ApiClient({ baseUrl: "http://x", fetchImpl: impl }).withToken(TOKEN);
    c.signOut();
    await expect(c.projects()).rejects.toMatchObject({ status: 401 });
    expect(calls).toHaveLength(0);
  });

  it("waits out Retry-After on reads, then succeeds", async () => {
    let n = 0;
    const { impl, calls } = fakeFetch([() => (n++ < 2 ? { status: 429, headers: { "Retry-After": "3" }, body: { error: "rate_limited" } } : { body: { projects: [] } })]);
    const sleeps: number[] = [];
    const seen: number[] = [];
    const c = new ApiClient({ baseUrl: "http://x", fetchImpl: impl, sleep: async (ms) => void sleeps.push(ms), onRateLimited: (s) => seen.push(s) }).withToken(TOKEN);
    await expect(c.projects()).resolves.toEqual({ projects: [] });
    expect(sleeps).toEqual([3000, 3000]);
    expect(seen).toEqual([3, 3]);
    expect(calls).toHaveLength(3);
  });

  it("gives up after the bounded number of retries and reports Retry-After", async () => {
    const { impl, calls } = fakeFetch([() => ({ status: 429, headers: { "Retry-After": "7" } })]);
    const c = new ApiClient({ baseUrl: "http://x", fetchImpl: impl, sleep: async () => {} }).withToken(TOKEN);
    const err = await c.projects().catch((e) => e);
    expect(err).toBeInstanceOf(RateLimitedError);
    expect(err.retryAfter).toBe(7);
    expect(calls).toHaveLength(3); // 1 + 2 retries
  });

  it("does not auto-wait for very long Retry-After values", async () => {
    const { impl, calls } = fakeFetch([() => ({ status: 429, headers: { "Retry-After": "600" } })]);
    const sleep = vi.fn();
    const c = new ApiClient({ baseUrl: "http://x", fetchImpl: impl, sleep }).withToken(TOKEN);
    await expect(c.projects()).rejects.toBeInstanceOf(RateLimitedError);
    expect(sleep).not.toHaveBeenCalled();
    expect(calls).toHaveLength(1);
  });

  it("never silently retries a write, and sends the Idempotency-Key", async () => {
    const { impl, calls } = fakeFetch([() => ({ status: 429, headers: { "Retry-After": "1" } })]);
    const sleep = vi.fn();
    const c = new ApiClient({ baseUrl: "http://x", fetchImpl: impl, sleep }).withToken(TOKEN);
    await expect(c.startRun("p1", "dash-key-1")).rejects.toBeInstanceOf(RateLimitedError);
    expect(calls).toHaveLength(1);
    expect((calls[0].init.headers as Record<string, string>)["Idempotency-Key"]).toBe("dash-key-1");
    expect(sleep).not.toHaveBeenCalled();
  });

  it("maps server errors and network failures without leaking details", async () => {
    const { impl } = fakeFetch([(u) => (u.pathname.endsWith("/nope") ? undefined : { status: 404, body: { error: "not_found" } })]);
    const c = new ApiClient({ baseUrl: "http://x", fetchImpl: impl }).withToken(TOKEN);
    await expect(c.project("missing")).rejects.toMatchObject({ status: 404, code: "not_found" });
    const down = new ApiClient({ baseUrl: "http://x", fetchImpl: (async () => { throw new TypeError("boom"); }) as typeof fetch }).withToken(TOKEN);
    await expect(down.projects()).rejects.toMatchObject({ status: 0, code: "network_error" });
    expect(new ApiError(500, "x")).toBeInstanceOf(Error);
  });

  it("generates valid idempotency keys (8-128 chars of the allowed set)", () => {
    const k = newIdempotencyKey();
    expect(k).toMatch(/^[A-Za-z0-9._:-]{8,128}$/);
    expect(newIdempotencyKey()).not.toBe(k);
  });
});

describe("contract with docs/openapi.json", () => {
  const spec = JSON.parse(readFileSync(resolve(__dirname, "../../../docs/openapi.json"), "utf8"));
  it.each(CLIENT_ENDPOINTS)("%s %s exists", (method, path) => {
    expect(spec.paths[path]?.[method.toLowerCase()]).toBeTruthy();
  });
  it("covers every authenticated operation of the spec the dashboard needs", () => {
    const mine = new Set(CLIENT_ENDPOINTS.map(([m, p]) => `${m} ${p}`));
    for (const [path, ops] of Object.entries(spec.paths as Record<string, Record<string, unknown>>)) {
      for (const m of Object.keys(ops)) {
        if (path === "/healthz") continue; // liveness probe, not used by the UI
        expect(mine.has(`${m.toUpperCase()} ${path}`), `${m} ${path} not covered`).toBe(true);
      }
    }
  });
});
