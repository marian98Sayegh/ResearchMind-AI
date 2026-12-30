import { useEffect, useRef, useState } from "react";
import { ApiClient, ApiError } from "../api/client";
import type { AuthUser, Meta } from "../api/types";
import { Banner, ErrorNote } from "../components/ui";
import { Logo } from "../components/icons";
import { AccountCard } from "./Account";

const DEFAULT_URL = ((import.meta as unknown as { env?: Record<string, string> }).env?.VITE_API_URL) ?? "http://127.0.0.1:8765";

const KNOWN = [
  { name: "Real API", url: "http://127.0.0.1:8765" },
  { name: "Fixture demo API", url: "http://127.0.0.1:8766" },
];

/** Sign-in page: an account (email + password) first; the API-token form that existed before accounts stays available under "Developer access". */
export function Login({ onSignedIn, initial = "signin", expired = false }: { onSignedIn: (c: ApiClient, m: Meta, user: AuthUser | null) => void; initial?: "signin" | "register"; expired?: boolean }) {
  const [devOpen, setDevOpen] = useState(false); // the developer form probes local servers only once it is opened: the account page itself talks to one server
  return (
    <div className="login-wrap"><div className="login-stack">
      <AccountCard initial={initial} expired={expired} onSignedIn={(client, user, meta) => onSignedIn(client, meta, user)} />
      <details className="devaccess" onToggle={(e) => setDevOpen(e.currentTarget.open)}>
        <summary>Developer access: connect with an API token</summary>
        <TokenForm probe={devOpen} onSignedIn={(c, m) => onSignedIn(c, m, null)} />
      </details>
    </div></div>
  );
}

function TokenForm({ onSignedIn, probe }: { onSignedIn: (c: ApiClient, m: Meta) => void; probe: boolean }) {
  const [url, setUrl] = useState(DEFAULT_URL);
  const [token, setToken] = useState("");
  const [meta, setMeta] = useState<Meta | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const [tried, setTried] = useState("");
  const touchedRef = useRef(false); // the user typed or picked an address: never overwrite it
  const [found, setFound] = useState<Record<string, Meta | null>>({});

  // Ask each known local server who it is (public /v1/meta, no token) and preselect one that is actually running.
  useEffect(() => {
    if (!probe) return;
    let alive = true;
    void Promise.all(KNOWN.map((k) => new ApiClient({ baseUrl: k.url }).meta().then((m) => [k.url, m] as const, () => [k.url, null] as const))).then((rows) => {
      if (!alive) return;
      setFound(Object.fromEntries(rows));
      if (!(import.meta as unknown as { env?: Record<string, string> }).env?.VITE_API_URL && !rows.some(([u, m]) => u === DEFAULT_URL && m)) {
        const up = rows.find(([, m]) => m);
        if (up) setUrl((cur) => (touchedRef.current ? cur : up[0]));
      }
    });
    return () => { alive = false; };
  }, [probe]);

  async function connect(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const base = new ApiClient({ baseUrl: url });
      const m = await base.meta();
      setMeta(m);
      const c = base.withToken(token.trim());
      await c.projects(); // proves the token works before entering the app
      setToken(""); // the form no longer holds it; only the client's private field does
      onSignedIn(c, m);
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError(0, "unexpected_error"));
      setTried(url);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="login tokenform" aria-label="Connect with an API token">
      <h2><Logo size={22} /> API token</h2>
      <p className="muted">For scripts and local servers. The token is kept in this tab's memory only; reloading the page signs you out.</p>
      {meta && <Banner mode={meta.mode} label={meta.label} localOnly={meta.local_only} />}
      <form onSubmit={connect} autoComplete="off">
        <div className="row" aria-label="Known local servers">
          {KNOWN.map((k) => {
            const m = found[k.url];
            return <button type="button" key={k.url} className={url === k.url ? "" : "ghost"} onClick={() => { touchedRef.current = true; setUrl(k.url); }}>{k.name}{m ? ` · running (${m.mode === "fixture_demo" ? "demo" : "real"})` : k.url in found ? " · not running" : " · checking…"}</button>;
          })}
        </div>
        <label>API address<input value={url} onChange={(e) => { touchedRef.current = true; setUrl(e.target.value); }} required inputMode="url" /></label>
        <label>Access token<input type="password" value={token} onChange={(e) => setToken(e.target.value)} required autoComplete="off" spellCheck={false} /></label>
        <button disabled={busy || !token}>{busy ? "Connecting…" : "Connect"}</button>
      </form>
      <ErrorNote error={error} />
      {error?.code === "network_error" && <p className="muted">Tried {tried}. Check that this is the server you started (demo: port 8766, real: port 8765).</p>}
    </section>
  );
}
