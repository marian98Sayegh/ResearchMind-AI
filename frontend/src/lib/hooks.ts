import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, MIN_POLL_MS, RateLimitedError, newIdempotencyKey } from "../api/client";

export interface Loaded<T> {
  data: T | null;
  error: ApiError | null;
  loading: boolean;
  reload: () => void;
}

/** Load once (and on `deps` change). No stale data from another key is ever shown: data resets while loading a new key. */
export function useLoad<T>(fn: (() => Promise<T>) | null, deps: unknown[]): Loaded<T> {
  const [state, set] = useState<{ data: T | null; error: ApiError | null; loading: boolean }>({ data: null, error: null, loading: fn !== null });
  const [tick, setTick] = useState(0);
  const alive = useRef(0);
  useEffect(() => {
    if (!fn) return;
    const id = ++alive.current;
    set({ data: null, error: null, loading: true });
    fn().then(
      (data) => id === alive.current && set({ data, error: null, loading: false }),
      (e) => id === alive.current && set({ data: null, error: e instanceof ApiError ? e : new ApiError(0, "unexpected_error"), loading: false }),
    );
    return () => { alive.current++; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);
  return { ...state, reload: useCallback(() => setTick((t) => t + 1), []) };
}

/**
 * Poll while `active`. Never faster than MIN_POLL_MS, waits out Retry-After after a 429, and backs off after errors.
 * `fn` returns true when polling should stop.
 */
export function usePoll(fn: () => Promise<boolean | void>, active: boolean, intervalMs = MIN_POLL_MS) {
  const ref = useRef(fn);
  ref.current = fn;
  const [waiting, setWaiting] = useState<number | null>(null);
  useEffect(() => {
    if (!active) return;
    let stop = false;
    let timer: ReturnType<typeof setTimeout>;
    let failures = 0;
    const loop = async () => {
      let delay = Math.max(intervalMs, MIN_POLL_MS);
      try {
        const done = await ref.current();
        failures = 0;
        setWaiting(null);
        if (done === true) return;
      } catch (e) {
        if (e instanceof RateLimitedError) {
          delay = Math.max(delay, e.retryAfter * 1000);
          setWaiting(e.retryAfter);
        } else {
          failures++;
          delay = Math.min(60_000, delay * 2 ** failures);
        }
      }
      if (!stop) timer = setTimeout(loop, delay);
    };
    void loop();
    return () => { stop = true; clearTimeout(timer); };
  }, [active, intervalMs]);
  return { rateLimitedFor: waiting };
}

/**
 * A write action with a stable Idempotency-Key: a retry of the SAME request (after a timeout or a 429) reuses the key so the server
 * cannot do it twice; a different request gets a new key; success clears it.
 */
export function useAction<A extends unknown[], R>(fn: (key: string, ...args: A) => Promise<R>) {
  const keyRef = useRef<{ sig: string; key: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const run = useCallback(async (...args: A): Promise<R | undefined> => {
    const sig = JSON.stringify(args);
    if (!keyRef.current || keyRef.current.sig !== sig) keyRef.current = { sig, key: newIdempotencyKey() };
    setBusy(true);
    setError(null);
    try {
      const out = await fn(keyRef.current.key, ...args);
      keyRef.current = null;
      return out;
    } catch (e) {
      setError(e instanceof ApiError ? e : new ApiError(0, "unexpected_error"));
      return undefined;
    } finally {
      setBusy(false);
    }
  }, [fn]);
  return { run, busy, error };
}
