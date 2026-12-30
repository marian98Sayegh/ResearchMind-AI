import { useEffect, useRef, useState } from "react";
import { ApiClient, ApiError, RateLimitedError } from "../api/client";
import type { AccountNotice, AuthUser, Meta } from "../api/types";
import { ACCOUNT_URL } from "../lib/config";
import { hashToken, href, scrubHashToken } from "../lib/route";
import { cleanText } from "../lib/sanitize";
import { Logo } from "../components/icons";

const REASONS: Record<string, string> = {
  too_short: "Use at least 12 characters. A few unrelated words make a strong, easy-to-remember passphrase.",
  too_long: "That is longer than 128 characters.",
  too_common: "That password is too easy to guess. Try a few unrelated words instead.",
};

/** Plain-language text for an account error. Never shows what the server sent beyond a fixed code. */
export function accountMessage(e: ApiError | null): string | null {
  if (!e) return null;
  if (e instanceof RateLimitedError || e.status === 429) return `Too many attempts. Please wait ${e instanceof RateLimitedError ? e.retryAfter : "a moment"} seconds and try again.`;
  switch (e.code) {
    case "invalid_credentials": return "That email and password do not match.";
    case "email_not_verified": return "This account is not active yet. Open the link in the verification email first.";
    case "invalid_email": return "That does not look like an email address.";
    case "weak_password": return REASONS[e.reason ?? ""] ?? "Choose a stronger password.";
    case "invalid_or_expired_token": return "This link is no longer valid. It may have expired or been used already.";
    case "email_delivery_failed": return "The email could not be sent right now, so nothing was delivered. Please try again later.";
    case "origin_not_allowed": case "csrf_failed": return "The request was blocked for your safety. Reload the page and try again.";
    case "network_error": return "Cannot reach the ResearchMind server. Is it running?";
    case "accounts_disabled": return "Accounts are not enabled on this server.";
    default: return `Something went wrong (${cleanText(e.code)}).`;
  }
}

function Problem({ error }: { error: ApiError | null }) {
  const m = accountMessage(error);
  return m ? <div className="callout err" role="alert">{m}</div> : null;
}

/** What an account request actually did. A simulated message is labelled as such and never described as sent. */
export function Notice({ notice }: { notice: AccountNotice }) {
  return (
    <div className={`callout ${notice.simulated ? "warn" : "info"}`} role="status">
      {notice.simulated && <strong>Simulated email · </strong>}
      {cleanText(notice.note)}
      {notice.simulated && <div className="muted" style={{ marginTop: ".4rem" }}>To read it, run <code>python scripts/dev_mailbox.py</code> on the machine that runs the API.</div>}
    </div>
  );
}

function PasswordField({ label, value, onChange, autoComplete, hint }: { label: string; value: string; onChange: (v: string) => void; autoComplete: string; hint?: string }) {
  const [shown, setShown] = useState(false);
  return (
    <label>{label}
      <span className="pwrow">
        <input type={shown ? "text" : "password"} value={value} onChange={(e) => onChange(e.target.value)} required autoComplete={autoComplete} spellCheck={false} maxLength={128} />
        <button type="button" className="ghost" aria-pressed={shown} onClick={() => setShown(!shown)}>{shown ? "Hide" : "Show"}</button>
      </span>
      {hint && <span className="hint">{hint}</span>}
    </label>
  );
}

type Mode = "signin" | "register" | "forgot";
const base = () => new ApiClient({ baseUrl: ACCOUNT_URL });

/** Sign in, create an account, or ask for a password reset. */
export function AccountCard({ initial = "signin", onSignedIn, expired }: { initial?: Mode; onSignedIn: (client: ApiClient, user: AuthUser, meta: Meta) => void; expired?: boolean }) {
  const [mode, setMode] = useState<Mode>(initial);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [done, setDone] = useState<AccountNotice | null>(null);
  const [resent, setResent] = useState<AccountNotice | null>(null);
  const live = useRef(true);
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);

  const go = (m: Mode) => { setMode(m); setError(null); setDone(null); setResent(null); setPassword(""); };
  async function run(work: () => Promise<void>) {
    setBusy(true); setError(null);
    try { await work(); } catch (e) { if (live.current) setError(e instanceof ApiError ? e : new ApiError(0, "unexpected_error")); } finally { if (live.current) setBusy(false); }
  }
  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    void run(async () => {
      const b = base();
      if (mode === "signin") {
        const { client, user } = await b.login(email.trim(), password);
        setPassword("");
        onSignedIn(client, user, await client.meta());
      } else if (mode === "register") {
        setDone(await b.register({ email: email.trim(), password, display_name: name.trim() || undefined }));
        setPassword("");
      } else {
        setDone(await b.requestReset(email.trim()));
      }
    });
  };
  const resend = () => void run(async () => setResent(await base().resendVerification(email.trim())));

  if (done) {
    return (
      <section className="login" aria-label="Check your email">
        <h1><Logo size={30} /> Check your email</h1>
        <p className="muted">{done.simulated
          ? (mode === "register" ? "Your account is created but stays inactive until its address is confirmed. This server is in local test mode, so the confirmation message was written to a local mailbox instead of being emailed."
            : "If that address has an account, a reset message was written to the local test mailbox. This server does not send real email.")
          : (mode === "register" ? `If ${cleanText(email)} can be used, a confirmation link has been requested. Your account stays inactive until you open that link.`
            : "If that address has an account, a reset link has been requested.")}</p>
        <Notice notice={done} />
        {resent && <Notice notice={resent} />}
        <Problem error={error} />
        <div className="row">
          {mode === "register" && <button className="ghost" onClick={resend} disabled={busy}>Send the link again</button>}
          <button onClick={() => go("signin")}>Back to sign in</button>
        </div>
      </section>
    );
  }
  const unverified = error?.code === "email_not_verified";
  return (
    <section className="login" aria-label={mode === "signin" ? "Sign in" : mode === "register" ? "Create account" : "Reset password"}>
      <h1><Logo size={30} /> ResearchMind</h1>
      {expired && mode === "signin" && <div className="callout info" role="status">Your session ended. Please sign in again.</div>}
      {mode !== "forgot" && (
        <div className="seg" role="group" aria-label="Account">
          <button type="button" aria-label="Sign in with an existing account" aria-pressed={mode === "signin"} onClick={() => go("signin")}>Sign in</button>
          <button type="button" aria-label="Create a new account" aria-pressed={mode === "register"} onClick={() => go("register")}>Create account</button>
        </div>
      )}
      <p className="muted">{mode === "signin" ? "Your projects, reports and settings are private to your account." : mode === "register" ? "We will email a link to confirm the address before the account is activated." : "Enter your address and we will email a link to choose a new password."}</p>
      <form onSubmit={submit} aria-label={mode === "signin" ? "Sign in form" : mode === "register" ? "Create account form" : "Reset password form"}>
        {mode === "register" && <label>Name <span className="muted">(optional)</span><input name="name" value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" maxLength={80} /></label>}
        <label>Email<input name="email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required autoComplete="email" inputMode="email" maxLength={254} /></label>
        {mode !== "forgot" && <PasswordField label="Password" value={password} onChange={setPassword} autoComplete={mode === "signin" ? "current-password" : "new-password"}
          hint={mode === "register" ? "At least 12 characters. Longer is better than clever." : undefined} />}
        <Problem error={error} />
        {unverified && <div className="row"><button type="button" className="ghost" onClick={resend} disabled={busy}>Send a new verification email</button></div>}
        {resent && <Notice notice={resent} />}
        <button disabled={busy || !email || (mode !== "forgot" && !password)}>
          {busy ? "Please wait…" : mode === "signin" ? "Sign in" : mode === "register" ? "Create account" : "Send reset link"}
        </button>
      </form>
      <p className="muted links">
        {mode === "signin" && <button type="button" className="linklike" onClick={() => go("forgot")}>Forgot your password?</button>}
        {mode === "forgot" && <button type="button" className="linklike" onClick={() => go("signin")}>Back to sign in</button>}
      </p>
    </section>
  );
}

/** The page behind the link in the verification email. The token is read from the URL fragment, removed from the address bar, and used once. */
export function VerifyEmailPage() {
  const [state, setState] = useState<"working" | "ok" | "bad" | "missing">("working");
  const [error, setError] = useState<ApiError | null>(null);
  const [again, setAgain] = useState("");
  const [sent, setSent] = useState<AccountNotice | null>(null);
  const started = useRef(false);
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    const token = hashToken();
    scrubHashToken("verify");
    if (!token) { setState("missing"); return; }
    base().verifyEmail(token).then(() => setState("ok"), (e) => { setError(e instanceof ApiError ? e : null); setState("bad"); });
  }, []);
  return (
    <div className="login-wrap"><section className="login" aria-label="Verify email">
      <h1><Logo size={30} /> Verify your email</h1>
      {state === "working" && <p role="status" aria-busy="true">Checking your link…</p>}
      {state === "ok" && <><div className="callout ok" role="status">Your email address is verified and your account is active.</div><a className="cta" href={href("login")}>Sign in</a></>}
      {(state === "bad" || state === "missing") && (<>
        <div className="callout err" role="alert">{state === "missing" ? "This page needs the link from your verification email." : accountMessage(error) ?? "This link could not be used."}</div>
        <form onSubmit={(e) => { e.preventDefault(); base().resendVerification(again.trim()).then(setSent, (er) => setError(er instanceof ApiError ? er : null)); }}>
          <label>Send a new link to<input type="email" value={again} onChange={(e) => setAgain(e.target.value)} required autoComplete="email" /></label>
          <button disabled={!again}>Send a new link</button>
        </form>
        {sent && <Notice notice={sent} />}
      </>)}
    </section></div>
  );
}

/** The page behind the link in the password-reset email. */
export function ResetPasswordPage() {
  const [token] = useState<string | null>(() => hashToken());
  const [pw, setPw] = useState("");
  const [pw2, setPw2] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [ok, setOk] = useState(false);
  useEffect(() => { scrubHashToken("reset"); }, []);
  const mismatch = pw2 !== "" && pw !== pw2;
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!token || mismatch) return;
    setBusy(true); setError(null);
    try { await base().confirmReset(token, pw); setPw(""); setPw2(""); setOk(true); } catch (er) { setError(er instanceof ApiError ? er : new ApiError(0, "unexpected_error")); } finally { setBusy(false); }
  }
  return (
    <div className="login-wrap"><section className="login" aria-label="Choose a new password">
      <h1><Logo size={30} /> New password</h1>
      {ok ? <><div className="callout ok" role="status">Your password was changed and every session was signed out.</div><a className="cta" href={href("login")}>Sign in</a></> : !token ? (
        <><div className="callout err" role="alert">This page needs the link from your password-reset email.</div><a className="cta" href={href("login")}>Back to sign in</a></>
      ) : (
        <form onSubmit={submit}>
          <PasswordField label="New password" value={pw} onChange={setPw} autoComplete="new-password" hint="At least 12 characters." />
          <PasswordField label="Repeat the new password" value={pw2} onChange={setPw2} autoComplete="new-password" />
          {mismatch && <div className="callout warn" role="alert">The two passwords differ.</div>}
          <Problem error={error} />
          {error?.code === "invalid_or_expired_token" && <p className="muted"><a href={href("login")}>Ask for a new reset link</a> from the sign-in page.</p>}
          <button disabled={busy || !pw || mismatch}>{busy ? "Saving…" : "Change password"}</button>
        </form>
      )}
    </section></div>
  );
}
