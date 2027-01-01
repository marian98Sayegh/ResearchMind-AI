import type {
  AccountNotice, AuthUser, LoginOut, SessionOut, Activity, ClaimDetail, ContradictionList, CreateProject, Meta, Metrics, PlanVersion, PlanVersionList, ProjectList, ProjectStatus,
  Eligibility, Report, ProviderList, RoutingProposal, RoutingState, RunList, RunStatus,
} from "./types";

export class ApiError extends Error {
  constructor(public status: number, public code: string, public requestId: string | null = null, public reason: string | null = null) {
    super(`${status} ${code}`);
  }
}

/** The server said "slow down". `retryAfter` (seconds) comes from its Retry-After header. */
export class RateLimitedError extends ApiError {
  constructor(public retryAfter: number, requestId: string | null = null) {
    super(429, "rate_limited", requestId);
  }
}

export const MAX_AUTO_WAIT_S = 30;
export const MIN_POLL_MS = 3000; // polling is never faster than this

export type Sleep = (ms: number) => Promise<void>;
const realSleep: Sleep = (ms) => new Promise((r) => setTimeout(r, ms));

export function newIdempotencyKey(): string {
  return `dash-${crypto.randomUUID()}`;
}

export interface ClientOptions {
  baseUrl: string;
  fetchImpl?: typeof fetch;
  sleep?: Sleep;
  maxRateLimitRetries?: number;
  onRateLimited?: (retryAfter: number) => void;
  /** Called when a signed-in session is rejected (expired, revoked, signed out elsewhere). */
  onUnauthorized?: () => void;
}

/**
 * Talks to the ResearchMind FastAPI contract (docs/openapi.json).
 * Two ways to be signed in, both held ONLY in this object's private fields (never localStorage, sessionStorage, the URL or the console):
 *  - an account session: the browser keeps an HttpOnly cookie that scripts cannot read; this object holds only the CSRF token that goes with it
 *  - an API token (developer access): sent as a bearer header, as before.
 * Reads are retried after a 429 once Retry-After has elapsed (bounded); writes are never retried silently: the caller sees the
 * RateLimitedError and may retry with the SAME Idempotency-Key.
 */
export class ApiClient {
  readonly baseUrl: string;
  #token: string | null;
  #csrf: string | null = null;
  #fetch: typeof fetch;
  #sleep: Sleep;
  #retries: number;
  #onRate?: (s: number) => void;
  #onUnauth?: () => void;
  #anon = false;

  constructor(opts: ClientOptions, token: string | null = null, csrf: string | null = null) {
    this.baseUrl = opts.baseUrl.replace(/\/+$/, "");
    this.#token = token;
    this.#fetch = opts.fetchImpl ?? ((...a) => fetch(...a));
    this.#sleep = opts.sleep ?? realSleep;
    this.#retries = opts.maxRateLimitRetries ?? 2;
    this.#onRate = opts.onRateLimited;
    this.#onUnauth = opts.onUnauthorized;
    this.#csrf = csrf;
  }

  #opts(): ClientOptions {
    return { baseUrl: this.baseUrl, fetchImpl: this.#fetch, sleep: this.#sleep, maxRateLimitRetries: this.#retries, onRateLimited: this.#onRate, onUnauthorized: this.#onUnauth };
  }

  /** A client for the anonymous public-demo visitor: it sends no credentials at all (no cookie, no token), so the server can only ever answer it with the read-only demo. */
  asVisitor(): ApiClient {
    const c = new ApiClient(this.#opts());
    c.#anon = true;
    return c;
  }

  withToken(token: string): ApiClient {
    return new ApiClient(this.#opts(), token);
  }

  /** A client for a signed-in account: the cookie travels by itself; writes carry this CSRF token. */
  withSession(csrf: string, onUnauthorized?: () => void): ApiClient {
    return new ApiClient({ ...this.#opts(), onUnauthorized: onUnauthorized ?? this.#onUnauth }, null, csrf);
  }

  /** The same signed-in client, told what to do if the server stops recognising the session (expired, revoked, signed out elsewhere). */
  onSessionLost(cb: () => void): ApiClient {
    return new ApiClient({ ...this.#opts(), onUnauthorized: cb }, this.#token, this.#csrf);
  }

  signOut() {
    this.#token = null;
    this.#csrf = null;
  }

  get hasToken() {
    return this.#token !== null;
  }

  get hasSession() {
    return this.#csrf !== null;
  }

  async request<T>(method: "GET" | "POST" | "PUT" | "DELETE", path: string, opts: { body?: unknown; idempotencyKey?: string; auth?: boolean; cookies?: boolean } = {}): Promise<T> {
    const auth = opts.auth ?? true;
    const reads = method === "GET";
    const withCookies = opts.cookies === true || (auth && this.#token === null && this.#csrf !== null);
    let csrfRetried = false;
    for (let attempt = 0; ; attempt++) {
      const headers: Record<string, string> = { Accept: "application/json" };
      if (auth) {
        if (this.#token) headers.Authorization = `Bearer ${this.#token}`;
        else if (this.#csrf !== null) { if (!reads) headers["X-CSRF-Token"] = this.#csrf; }
        else if (!this.#anon || !reads) throw new ApiError(401, "not_signed_in");
      } else if (withCookies && !reads && this.#csrf !== null) headers["X-CSRF-Token"] = this.#csrf;
      if (opts.body !== undefined) headers["Content-Type"] = "application/json";
      if (opts.idempotencyKey) headers["Idempotency-Key"] = opts.idempotencyKey;
      let res: Response;
      try {
        res = await this.#fetch(`${this.baseUrl}${path}`, {
          method, headers, body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
          credentials: withCookies ? "include" : "omit", cache: "no-store", referrerPolicy: "no-referrer",
        });
      } catch {
        throw new ApiError(0, "network_error");
      }
      const rid = res.headers.get("X-Request-Id");
      if (res.status === 429) {
        const wait = Math.max(1, Math.ceil(Number(res.headers.get("Retry-After")) || 1));
        this.#onRate?.(wait);
        if (reads && attempt < this.#retries && wait <= MAX_AUTO_WAIT_S) {
          await this.#sleep(wait * 1000);
          continue;
        }
        throw new RateLimitedError(wait, rid);
      }
      let data: unknown = null;
      try {
        data = await res.json();
      } catch {
        /* non-JSON body */
      }
      if (!res.ok) {
        const code = typeof (data as { error?: unknown } | null)?.error === "string" ? (data as { error: string }).error : "request_failed";
        if (res.status === 403 && code === "csrf_failed" && withCookies && !csrfRetried) {
          csrfRetried = true;  // the server restarted and forgot its CSRF key: fetch a fresh token once and repeat (it refused before doing anything)
          if (await this.refreshCsrf()) continue;
        }
        if (res.status === 401 && auth && this.#token === null && this.#csrf !== null) this.#onUnauth?.();
        const reason = typeof (data as { reason?: unknown } | null)?.reason === "string" ? (data as { reason: string }).reason : null;
        throw new ApiError(res.status, code, rid, reason);
      }
      return data as T;
    }
  }

  /** Asks the server who the cookie belongs to and replaces the CSRF token. False if there is no live session. */
  async refreshCsrf(): Promise<boolean> {
    try {
      const s = await this.request<SessionOut>("GET", "/v1/auth/session", { auth: false, cookies: true });
      if (s.authenticated && s.csrf_token) { this.#csrf = s.csrf_token; return true; }
    } catch { /* fall through */ }
    return false;
  }

  // ---- accounts (cookies, not tokens; the server answers the same whether or not an address is known)
  sessionInfo = () => this.request<SessionOut>("GET", "/v1/auth/session", { auth: false, cookies: true });
  register = (body: { email: string; password: string; display_name?: string }) => this.request<AccountNotice>("POST", "/v1/auth/register", { body, auth: false, cookies: true });
  verifyEmail = (token: string) => this.request<AccountNotice>("POST", "/v1/auth/verify-email", { body: { token }, auth: false, cookies: true });
  resendVerification = (email: string) => this.request<AccountNotice>("POST", "/v1/auth/resend-verification", { body: { email }, auth: false, cookies: true });
  requestReset = (email: string) => this.request<AccountNotice>("POST", "/v1/auth/password-reset/request", { body: { email }, auth: false, cookies: true });
  confirmReset = (token: string, newPassword: string) => this.request<AccountNotice>("POST", "/v1/auth/password-reset/confirm", { body: { token, new_password: newPassword }, auth: false, cookies: true });
  async login(email: string, password: string, onUnauthorized?: () => void): Promise<{ client: ApiClient; user: AuthUser }> {
    const out = await this.request<LoginOut>("POST", "/v1/auth/login", { body: { email, password }, auth: false, cookies: true });
    return { client: this.withSession(out.csrf_token, onUnauthorized), user: out.user };
  }
  changePassword = (current: string, next: string) => this.request<AccountNotice>("POST", "/v1/auth/change-password", { body: { current_password: current, new_password: next } });
  logoutEverywhere = () => this.request<null>("POST", "/v1/auth/logout-everywhere");
  /** Ends the account session on the server (the cookie is revoked and cleared), then forgets the CSRF token here. Always clears locally. */
  async endSession(): Promise<void> {
    try {
      if (this.#csrf !== null) await this.request<null>("POST", "/v1/auth/logout");
    } catch { /* the server may already have dropped it; signing out locally is what matters */ }
    this.signOut();
  }

  // ---- endpoints (paths mirror docs/openapi.json; a test checks that)
  meta = () => this.request<Meta>("GET", "/v1/meta", { auth: false });
  projects = () => this.request<ProjectList>("GET", "/v1/projects");
  project = (id: string) => this.request<ProjectStatus>("GET", `/v1/projects/${id}`);
  createProject = (body: CreateProject, key: string) => this.request<{ project_id: string; status: string }>("POST", "/v1/projects", { body, idempotencyKey: key });
  planVersions = (id: string) => this.request<PlanVersionList>("GET", `/v1/projects/${id}/plan-versions`);
  proposePlan = (id: string, plan: PlanVersion | Record<string, unknown>, key: string) =>
    this.request<{ version: number }>("POST", `/v1/projects/${id}/plan-versions`, { body: plan, idempotencyKey: key });
  decide = (id: string, version: number, approve: boolean, key: string) =>
    this.request<{ decision: string }>("POST", `/v1/projects/${id}/plan-versions/${version}/decision`, { body: { approve }, idempotencyKey: key });
  runs = (id: string) => this.request<RunList>("GET", `/v1/projects/${id}/runs`);
  startRun = (id: string, key: string) => this.request<{ run_id: string; status: string }>("POST", `/v1/projects/${id}/runs`, { idempotencyKey: key });
  run = (id: string, runId: string) => this.request<RunStatus>("GET", `/v1/projects/${id}/runs/${runId}`);
  activity = (id: string) => this.request<Activity>("GET", `/v1/projects/${id}/activity`);
  report = (id: string) => this.request<Report>("GET", `/v1/projects/${id}/reports/latest`);
  claim = (id: string, claimId: string) => this.request<ClaimDetail>("GET", `/v1/projects/${id}/claims/${claimId}`);
  contradictions = (id: string) => this.request<ContradictionList>("GET", `/v1/projects/${id}/contradictions`);
  eligibility = (id: string) => this.request<Eligibility>("GET", `/v1/projects/${id}/eligibility`);
  providers = () => this.request<ProviderList>("GET", "/v1/providers");
  setProviderKey = (name: string, apiKey: string) => this.request<null>("PUT", `/v1/providers/${encodeURIComponent(name)}/key`, { body: { key: apiKey } });
  deleteProviderKey = (name: string) => this.request<null>("DELETE", `/v1/providers/${encodeURIComponent(name)}/key`);
  routing = (id: string) => this.request<RoutingState>("GET", `/v1/projects/${id}/routing`);
  proposeRouting = (id: string, body: RoutingProposal, key: string) => this.request<{ version: number }>("POST", `/v1/projects/${id}/routing`, { body, idempotencyKey: key });
  decideRouting = (id: string, version: number, body: { approve: boolean; confirm_paid?: boolean; confirm_budget_microusd?: number }, key: string) =>
    this.request<{ decision: string }>("POST", `/v1/projects/${id}/routing/${version}/decision`, { body, idempotencyKey: key });
  metrics = (id: string) => this.request<Metrics>("GET", `/v1/projects/${id}/metrics`);
}

/** Endpoint templates the client uses, for the contract test. */
export const CLIENT_ENDPOINTS: [string, string][] = [
  ["GET", "/v1/auth/session"], ["POST", "/v1/auth/register"], ["POST", "/v1/auth/verify-email"], ["POST", "/v1/auth/resend-verification"], ["POST", "/v1/auth/login"],
  ["POST", "/v1/auth/logout"], ["POST", "/v1/auth/logout-everywhere"], ["POST", "/v1/auth/password-reset/request"], ["POST", "/v1/auth/password-reset/confirm"],
  ["POST", "/v1/auth/change-password"],
  ["GET", "/v1/meta"], ["GET", "/v1/projects"], ["POST", "/v1/projects"], ["GET", "/v1/projects/{project_id}"],
  ["GET", "/v1/projects/{project_id}/plan-versions"], ["POST", "/v1/projects/{project_id}/plan-versions"],
  ["POST", "/v1/projects/{project_id}/plan-versions/{version}/decision"], ["GET", "/v1/projects/{project_id}/runs"],
  ["POST", "/v1/projects/{project_id}/runs"], ["GET", "/v1/projects/{project_id}/runs/{run_id}"],
  ["GET", "/v1/projects/{project_id}/activity"], ["GET", "/v1/projects/{project_id}/reports/latest"],
  ["GET", "/v1/projects/{project_id}/claims/{claim_id}"], ["GET", "/v1/projects/{project_id}/contradictions"],
  ["GET", "/v1/projects/{project_id}/metrics"], ["GET", "/v1/providers"], ["GET", "/v1/projects/{project_id}/eligibility"], ["PUT", "/v1/providers/{name}/key"], ["DELETE", "/v1/providers/{name}/key"],
  ["GET", "/v1/projects/{project_id}/routing"], ["POST", "/v1/projects/{project_id}/routing"], ["POST", "/v1/projects/{project_id}/routing/{version}/decision"],
];
