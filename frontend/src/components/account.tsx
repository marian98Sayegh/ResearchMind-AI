import { useState } from "react";
import type { ApiClient } from "../api/client";
import type { AuthUser } from "../api/types";
import { useAction } from "../lib/hooks";
import { cleanText } from "../lib/sanitize";
import { ApiError } from "../api/client";
import { accountMessage } from "../pages/Account";

export function initials(user: AuthUser | null): string {
  const n = cleanText(user?.display_name).trim() || cleanText(user?.email);
  return (n.match(/[A-Za-z0-9]/g)?.slice(0, 2).join("") || "?").toUpperCase();
}

/** The signed-in account in the sidebar: who you are, change password, sign out here or everywhere. */
export function AccountPanel({ client, user, onSignedOut }: { client: ApiClient; user: AuthUser; onSignedOut: () => void }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="acct">
      <button className="acct-chip" onClick={() => setOpen(true)} aria-label={`Account: ${cleanText(user.email)}`}>
        <span className="avatar" aria-hidden="true">{initials(user)}</span>
        <span className="acct-id"><strong>{cleanText(user.display_name) || cleanText(user.email).split("@")[0]}</strong><span>{cleanText(user.email)}</span></span>
      </button>
      {open && <AccountModal client={client} user={user} onClose={() => setOpen(false)} onSignedOut={onSignedOut} />}
    </div>
  );
}

function AccountModal({ client, user, onClose, onSignedOut }: { client: ApiClient; user: AuthUser; onClose: () => void; onSignedOut: () => void }) {
  const [cur, setCur] = useState("");
  const [next, setNext] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const change = useAction((_key: string, a: string, b: string) => client.changePassword(a, b));
  const everywhere = useAction((_key: string) => client.logoutEverywhere());
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setMsg(null);
    const out = await change.run(cur, next);
    if (out) { setCur(""); setNext(""); setMsg(out.note); }
  }
  return (
    <div className="modal" role="dialog" aria-modal="true" aria-label="Account">
      <form onSubmit={submit}>
        <h3>Your account</h3>
        <dl className="kv"><dt>Name</dt><dd>{cleanText(user.display_name) || "—"}</dd><dt>Email</dt><dd>{cleanText(user.email)} <span className="muted">· verified</span></dd></dl>
        <h4>Change password</h4>
        <label>Current password<input type="password" value={cur} onChange={(e) => setCur(e.target.value)} required autoComplete="current-password" maxLength={128} /></label>
        <label>New password<input type="password" value={next} onChange={(e) => setNext(e.target.value)} required autoComplete="new-password" maxLength={128} /><span className="hint">At least 12 characters. Your other sessions are signed out.</span></label>
        {change.error && <div className="callout err" role="alert">{accountMessage(change.error)}</div>}
        {msg && <div className="callout ok" role="status">{cleanText(msg)}</div>}
        <div className="row" style={{ justifyContent: "space-between" }}>
          <button type="button" className="ghost" onClick={onClose}>Close</button>
          <button disabled={change.busy || !cur || !next}>{change.busy ? "Saving…" : "Change password"}</button>
        </div>
        <hr />
        <p className="muted">Signed in on a shared or lost device? End every session for this account.</p>
        {everywhere.error && <div className="callout err" role="alert">{accountMessage(everywhere.error as ApiError)}</div>}
        <button type="button" className="ghost" disabled={everywhere.busy} onClick={async () => { if ((await everywhere.run()) !== undefined) onSignedOut(); }}>Sign out everywhere</button>
      </form>
    </div>
  );
}
