import { act, renderHook } from "@testing-library/react";
import { MIN_POLL_MS, RateLimitedError } from "../api/client";
import { usePoll } from "../lib/hooks";

describe("usePoll", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("never polls faster than the floor, even if asked to", async () => {
    const fn = vi.fn().mockResolvedValue(false);
    renderHook(() => usePoll(fn, true, 100));
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(fn).toHaveBeenCalledTimes(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(MIN_POLL_MS - 1); });
    expect(fn).toHaveBeenCalledTimes(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(1); });
    expect(fn).toHaveBeenCalledTimes(2);
  });

  it("stops when the callback says it is done, and when deactivated", async () => {
    const fn = vi.fn().mockResolvedValue(true);
    renderHook(() => usePoll(fn, true));
    await act(async () => { await vi.advanceTimersByTimeAsync(MIN_POLL_MS * 5); });
    expect(fn).toHaveBeenCalledTimes(1);
    const g = vi.fn().mockResolvedValue(false);
    const { unmount } = renderHook(() => usePoll(g, true));
    await act(async () => { await vi.advanceTimersByTimeAsync(MIN_POLL_MS * 2 + 10); });
    const n = g.mock.calls.length;
    unmount();
    await act(async () => { await vi.advanceTimersByTimeAsync(MIN_POLL_MS * 5); });
    expect(g).toHaveBeenCalledTimes(n);
  });

  it("waits out Retry-After after a 429 and reports it", async () => {
    const fn = vi.fn().mockRejectedValueOnce(new RateLimitedError(20)).mockResolvedValue(true);
    const { result } = renderHook(() => usePoll(fn, true));
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(result.current.rateLimitedFor).toBe(20);
    await act(async () => { await vi.advanceTimersByTimeAsync(19_000); });
    expect(fn).toHaveBeenCalledTimes(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(1_000); });
    expect(fn).toHaveBeenCalledTimes(2);
    expect(result.current.rateLimitedFor).toBeNull();
  });

  it("backs off exponentially after other errors", async () => {
    const fn = vi.fn().mockRejectedValue(new Error("x"));
    renderHook(() => usePoll(fn, true));
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    await act(async () => { await vi.advanceTimersByTimeAsync(MIN_POLL_MS * 2 - 1); });
    expect(fn).toHaveBeenCalledTimes(1); // first retry waits 2x the floor
    await act(async () => { await vi.advanceTimersByTimeAsync(1); });
    expect(fn).toHaveBeenCalledTimes(2);
  });
});
