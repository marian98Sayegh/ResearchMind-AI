import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "../App";
import { ApiClient, ApiError } from "../api/client";
import { META_REAL, fakeFetch, type Route } from "./helpers";

const CSRF = "c".repeat(64);
const USER = { user_id: "11111111-aaaa-4aaa-8aaa-111111111111", email: "ada@example.test", display_name: "Ada" };
const PID = "22222222-2222-4222-8222-222222222222";
const SIM = { status: "verification_required", mail_mode: "local_test", simulated: true, note: "Local test mode: no email was sent. The message was written to the local test mailbox on the server (see docs/ACCOUNTS.md)." };
const SMTP = { status: "verification_required", mail_mode: "smtp", simulated: false, note: "If this address can be used, an email about verifying your account has been handed to the mail server. Check your inbox and your spam folder." };
const TOKEN = "T".repeat(43);

const json = (body: unknown, status = 200, headers: Record<string, string> = {}) => ({ body, status, headers });
const at = (path: string, method: string, out: () => ReturnType<typeof json>): Route => (u, i) => (u.pathname === path && (i.method ?? "GET") === method ? out() : undefined);
const workspace: Route[] = [
  at("/v1/meta", "GET", () => json(META_REAL)),
  at("/v1/projects", "GET", () => json({ projects: [{ project_id: PID, title: "Debate research", status: "active", active_plan_version: 1, created_at: "2026-12-01T10:00:00Z" }] })),
  (u) => (u.pathname === `/v1/projects/${PID}` ? json({ project_id: PID, title: "Debate research", status: "active", active_plan_version: 1, coverage: {}, stopping: { target_papers: 10, verified_papers: 4, target_met: false } }) : undefined),
];
const loginOk = at("/v1/auth/login", "POST", () => json({ user: USER, csrf_token: CSRF, expires_at: "2027-01-01T00:00:00Z" }));

afterEach(() => { vi.unstubAllGlobals(); window.history.replaceState(null, "", "/"); window.location.hash = ""; localStorage.clear(); });
beforeEach(() => { localStorage.clear(); });

async function start(routes: Route[], hash = "") {
  const f = fakeFetch(routes);
  vi.stubGlobal("fetch", f.impl);
  window.location.hash = hash;
  render(<App />);
  return { user: userEvent.setup(), ...f };
}
const fill = async (user: ReturnType<typeof userEvent.setup>, email: string, pw: string) => {
  await user.type(screen.getByLabelText("Email"), email);
  await user.type(screen.getByLabelText(/^password/i), pw);
};

describe("ApiClient: account sessions", () => {
  const mk = (routes: Route[], extra: Partial<ConstructorParameters<typeof ApiClient>[0]> = {}) => {
    const f = fakeFetch(routes);
    return { ...f, c: new ApiClient({ baseUrl: "http://localhost:8765", fetchImpl: f.impl, sleep: async () => {}, ...extra }) };
  };
  const hdr = (c: { init: RequestInit }) => c.init.headers as Record<string, string>;

  it("signs in with cookies, then sends the CSRF token on writes only and never an Authorization header", async () => {
    const { c, calls } = mk([loginOk, at("/v1/projects", "GET", () => json({ projects: [] })), at("/v1/projects", "POST", () => json({ project_id: PID, status: "AWAITING_APPROVAL" }, 201))]);
    const { client } = await c.login("ada@example.test", "pw");
    await client.projects();
    await client.createProject({ title: "t", plan: {} as never }, "k-12345678");
    expect(calls[0].init.credentials).toBe("include");
    const [, read, write] = calls;
    expect(read.init.credentials).toBe("include");
    expect(hdr(read)["X-CSRF-Token"]).toBeUndefined();
    expect(hdr(write)["X-CSRF-Token"]).toBe(CSRF);
    expect([hdr(read), hdr(write), hdr(calls[0])].every((h) => h.Authorization === undefined)).toBe(true);
  });

  it("keeps API-token mode exactly as before: bearer header, cookies omitted", async () => {
    const { c, calls } = mk([at("/v1/projects", "GET", () => json({ projects: [] }))]);
    await c.withToken("tok-1").projects();
    expect(hdr(calls[0]).Authorization).toBe("Bearer tok-1");
    expect(calls[0].init.credentials).toBe("omit");
  });

  it("repeats a refused write once after fetching a fresh CSRF token (a server restart forgets its key)", async () => {
    let first = true;
    const { c, calls } = mk([loginOk,
      at("/v1/auth/session", "GET", () => json({ authenticated: true, user: USER, csrf_token: "f".repeat(64) })),
      at("/v1/projects", "POST", () => { if (first) { first = false; return json({ error: "csrf_failed" }, 403); } return json({ project_id: PID, status: "AWAITING_APPROVAL" }, 201); })]);
    const { client } = await c.login("a@b.example.test", "pw");
    await client.createProject({ title: "t", plan: {} as never }, "k-12345678");
    const writes = calls.filter((x) => x.url.pathname === "/v1/projects");
    expect(writes.map((w) => hdr(w)["X-CSRF-Token"])).toEqual([CSRF, "f".repeat(64)]);
  });

  it("tells the app when the session is rejected, and ends a session on the server before forgetting it", async () => {
    const lost = vi.fn();
    const { c, calls } = mk([loginOk, at("/v1/projects", "GET", () => json({ error: "authentication required" }, 401)), at("/v1/auth/logout", "POST", () => json(null, 204))], { onUnauthorized: lost });
    const { client } = await c.login("a@b.example.test", "pw");
    await expect(client.projects()).rejects.toMatchObject({ status: 401 });
    expect(lost).toHaveBeenCalledOnce();
    await client.endSession();
    expect(calls.some((x) => x.url.pathname === "/v1/auth/logout" && hdr(x)["X-CSRF-Token"] === CSRF)).toBe(true);
    expect(client.hasSession).toBe(false);
    await expect(client.projects()).rejects.toMatchObject({ code: "not_signed_in" });
  });

  it("never writes the CSRF token, a password or a session to browser storage", async () => {
    const set = vi.spyOn(Storage.prototype, "setItem");
    const { c } = mk([loginOk]);
    await c.login("ada@example.test", "a-very-secret-passphrase");
    expect(JSON.stringify(set.mock.calls)).not.toMatch(/a-very-secret|cccccccc|ada@example/);
    set.mockRestore();
  });

  it("carries the server's reason code on an error so a form can explain it", async () => {
    const { c } = mk([at("/v1/auth/register", "POST", () => json({ error: "weak_password", reason: "too_short" }, 422))]);
    await expect(c.register({ email: "a@b.example.test", password: "x" })).rejects.toSatisfy((e: unknown) => e instanceof ApiError && e.code === "weak_password" && e.reason === "too_short");
  });
});

describe("account screens", () => {
  it("shows an account form first and keeps the API-token form under developer access", async () => {
    await start(workspace, "#/login");
    expect(screen.getByRole("form", { name: "Sign in form" })).toBeInTheDocument();
    expect(screen.getByText(/developer access/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/access token/i)).toBeInTheDocument();
  });

  it("registers, then says honestly that a simulated email was NOT sent", async () => {
    const { user, calls } = await start([at("/v1/auth/register", "POST", () => json(SIM, 202)), ...workspace], "#/register");
    await user.type(screen.getByLabelText(/^name/i), "Ada");
    await fill(user, "ada@example.test", "purple-otter-sings-quietly");
    await user.click(screen.getByRole("button", { name: "Create account" }));
    const status = await screen.findByRole("status");
    expect(status).toHaveTextContent(/simulated email/i);
    expect(status).toHaveTextContent(/no email was sent/i);
    expect(screen.getByRole("heading", { name: /check your email/i })).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/we sent|was sent to|has been sent/i);
    const body = JSON.parse(String(calls.find((c) => c.url.pathname === "/v1/auth/register")!.init.body));
    expect(body).toEqual({ email: "ada@example.test", password: "purple-otter-sings-quietly", display_name: "Ada" });
    expect(JSON.stringify({ ...localStorage, ...sessionStorage })).not.toContain("purple-otter");
    expect((screen.queryByLabelText(/^password/i) as HTMLInputElement | null)?.value ?? "").toBe("");
  });

  it("describes real delivery as handed to a mail server, never as received", async () => {
    const { user } = await start([at("/v1/auth/register", "POST", () => json(SMTP, 202))], "#/register");
    await fill(user, "ada@example.test", "purple-otter-sings-quietly");
    await user.click(screen.getByRole("button", { name: "Create account" }));
    const status = await screen.findByRole("status");
    expect(status).toHaveTextContent(/handed to the mail server/i);
    expect(status).not.toHaveTextContent(/simulated|no email was sent/i);
  });

  it("explains a weak password and a failed delivery in plain words", async () => {
    let n = 0;
    const { user } = await start([at("/v1/auth/register", "POST", () => (n++ === 0 ? json({ error: "weak_password", reason: "too_short" }, 422) : json({ error: "email_delivery_failed" }, 503)))], "#/register");
    await fill(user, "ada@example.test", "short");
    await user.click(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/at least 12 characters/i);
    await user.click(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/nothing was delivered/i);
  });

  it("signs in to a personal My projects page that greets the user and lists only what the server returns", async () => {
    const { user, calls } = await start([loginOk, ...workspace], "#/login");
    await fill(user, "ada@example.test", "purple-otter-sings-quietly");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("heading", { name: "My projects" })).toBeInTheDocument();
    expect(screen.getByText(/welcome back, ada/i)).toBeInTheDocument();
    const card = within(await screen.findByRole("list", { name: "Projects" })).getByText("Debate research").closest("li")!;
    expect(await within(card).findByText(/4 of 10 verified papers/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /account: ada@example.test/i })).toBeInTheDocument();
    expect(calls.every((c) => !(c.init.headers as Record<string, string>).Authorization)).toBe(true);   // an account never uses a bearer token
    expect(localStorage.getItem("rm-had-session")).toBe("1");
    expect(JSON.stringify({ ...localStorage, ...sessionStorage })).not.toMatch(/purple-otter|cccccccc/);
  });

  it("sends an unverified user to resend the verification mail instead of signing in", async () => {
    const { user } = await start([at("/v1/auth/login", "POST", () => json({ error: "email_not_verified" }, 403)), at("/v1/auth/resend-verification", "POST", () => json(SIM, 202))], "#/login");
    await fill(user, "ada@example.test", "purple-otter-sings-quietly");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/not active yet/i);
    await user.click(screen.getByRole("button", { name: /send a new verification email/i }));
    expect(await screen.findByText(/simulated email/i)).toBeInTheDocument();
  });

  it("shows the same message whether or not an address has an account when asking for a reset", async () => {
    const { user } = await start([at("/v1/auth/password-reset/request", "POST", () => json({ status: "reset_requested", mail_mode: "local_test", simulated: true, note: SIM.note }, 202))], "#/login");
    await user.click(screen.getByRole("button", { name: /forgot your password/i }));
    await user.type(screen.getByLabelText("Email"), "anyone@example.test");
    await user.click(screen.getByRole("button", { name: /send reset link/i }));
    expect(await screen.findByText(/if that address has an account/i)).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/no account|not found|unknown/i);
  });
});

describe("one-time links", () => {
  it("verifies from the URL fragment, removes the token from the address bar, and uses it once", async () => {
    const { calls } = await start([at("/v1/auth/verify-email", "POST", () => json({ status: "verified", note: "ok" }))], `#/verify-email?token=${TOKEN}`);
    expect(await screen.findByText(/your account is active/i)).toBeInTheDocument();
    expect(calls.filter((c) => c.url.pathname === "/v1/auth/verify-email")).toHaveLength(1);
    expect(JSON.parse(String(calls[0].init.body))).toEqual({ token: TOKEN });
    expect(window.location.href).not.toContain(TOKEN);
    expect(calls.every((c) => !c.url.search.includes(TOKEN))).toBe(true);   // never in a request URL
  });

  it("explains an expired or used link and offers a new one", async () => {
    const { user } = await start([at("/v1/auth/verify-email", "POST", () => json({ error: "invalid_or_expired_token" }, 400)), at("/v1/auth/resend-verification", "POST", () => json(SIM, 202))], `#/verify-email?token=${TOKEN}`);
    expect(await screen.findByRole("alert")).toHaveTextContent(/no longer valid/i);
    await user.type(screen.getByLabelText(/send a new link to/i), "ada@example.test");
    await user.click(screen.getByRole("button", { name: "Send a new link" }));
    expect(await screen.findByText(/simulated email/i)).toBeInTheDocument();
  });

  it("asks for the link when the verification page is opened without one", async () => {
    await start([], "#/verify-email");
    expect(await screen.findByRole("alert")).toHaveTextContent(/needs the link from your verification email/i);
  });

  it("sets a new password from a reset link, checks that both entries match, and never keeps it", async () => {
    const { user, calls } = await start([at("/v1/auth/password-reset/confirm", "POST", () => json({ status: "password_changed", note: "ok" }))], `#/reset?token=${TOKEN}`);
    await user.type(screen.getByLabelText(/^new password/i), "seven-green-lanterns-hum");
    await user.type(screen.getByLabelText(/repeat the new password/i), "seven-green-lanterns-XX");
    expect(await screen.findByRole("alert")).toHaveTextContent(/differ/i);
    expect(screen.getByRole("button", { name: "Change password" })).toBeDisabled();
    await user.clear(screen.getByLabelText(/repeat the new password/i));
    await user.type(screen.getByLabelText(/repeat the new password/i), "seven-green-lanterns-hum");
    await user.click(screen.getByRole("button", { name: "Change password" }));
    expect(await screen.findByText(/password was changed/i)).toBeInTheDocument();
    expect(JSON.parse(String(calls[0].init.body))).toEqual({ token: TOKEN, new_password: "seven-green-lanterns-hum" });
    expect(window.location.href).not.toContain(TOKEN);
    expect(JSON.stringify({ ...localStorage, ...sessionStorage })).not.toContain("lanterns");
  });
});

describe("session lifecycle", () => {
  it("makes no network call for a first-time visitor and restores a returning user's session once", async () => {
    const first = await start([], "#/");
    expect(first.calls).toHaveLength(0);
    vi.unstubAllGlobals();
    localStorage.setItem("rm-had-session", "1");
    const { calls } = await start([at("/v1/auth/session", "GET", () => json({ authenticated: true, user: USER, csrf_token: CSRF, mail_mode: "local_test" })), ...workspace], "#/");
    expect(await screen.findByRole("heading", { name: "My projects" })).toBeInTheDocument();
    expect(calls.filter((c) => c.url.pathname === "/v1/auth/session")).toHaveLength(1);
  });

  it("forgets the hint when the server no longer knows the session", async () => {
    localStorage.setItem("rm-had-session", "1");
    await start([at("/v1/auth/session", "GET", () => json({ authenticated: false }))], "#/login");
    await waitFor(() => expect(localStorage.getItem("rm-had-session")).toBeNull());
    expect(screen.getByRole("form", { name: "Sign in form" })).toBeInTheDocument();
  });

  it("signs out on the server, clears the hint and returns to sign-in", async () => {
    const { user, calls } = await start([loginOk, at("/v1/auth/logout", "POST", () => json(null, 204)), ...workspace], "#/login");
    await fill(user, "ada@example.test", "purple-otter-sings-quietly");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    await screen.findByRole("heading", { name: "My projects" });
    await user.click(screen.getByRole("button", { name: "Sign out" }));
    expect(await screen.findByRole("form", { name: "Sign in form" })).toBeInTheDocument();
    expect(calls.some((c) => c.url.pathname === "/v1/auth/logout" && c.init.method === "POST")).toBe(true);
    expect(localStorage.getItem("rm-had-session")).toBeNull();
  });

  it("returns to sign-in with a clear message when the session expires mid-use", async () => {
    let expired = false;
    const { user } = await start([loginOk, (u) => (expired && u.pathname === `/v1/projects/${PID}` ? json({ error: "authentication required" }, 401) : undefined), ...workspace], "#/login");
    await fill(user, "ada@example.test", "purple-otter-sings-quietly");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    await screen.findByRole("heading", { name: "My projects" });
    expired = true;
    await user.click(await screen.findByRole("button", { name: /^open debate research/i }));
    expect(await screen.findByText(/your session ended/i)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "My projects" })).toBeNull();
  });

  it("changes the password from the account panel and signs out every session on request", async () => {
    const { user } = await start([loginOk, at("/v1/auth/change-password", "POST", () => json({ status: "password_changed", note: "Your password was changed. Your other sessions were signed out." })),
      at("/v1/auth/logout-everywhere", "POST", () => json(null, 204)), ...workspace], "#/login");
    await fill(user, "ada@example.test", "purple-otter-sings-quietly");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    await user.click(await screen.findByRole("button", { name: /account: ada@example.test/i }));
    const dialog = await screen.findByRole("dialog", { name: "Account" });
    await user.type(within(dialog).getByLabelText("Current password"), "purple-otter-sings-quietly");
    await user.type(within(dialog).getByLabelText(/^new password/i), "seven-green-lanterns-hum");
    await user.click(within(dialog).getByRole("button", { name: "Change password" }));
    expect(await within(dialog).findByText(/other sessions were signed out/i)).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: /sign out everywhere/i }));
    expect(await screen.findByRole("form", { name: "Sign in form" })).toBeInTheDocument();
  });

  it("still offers the API-token connection for developers", async () => {
    const { user } = await start([...workspace], "#/login");
    await user.type(screen.getByLabelText(/access token/i), "secret-token-xyz");
    await user.click(screen.getByRole("button", { name: /connect/i }));
    await screen.findByRole("navigation", { name: "Projects" });
    expect(screen.queryByRole("heading", { name: "My projects" })).toBeNull();   // token users have no account home
  });
});
