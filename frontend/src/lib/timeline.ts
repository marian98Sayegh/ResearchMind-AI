import { useCallback, useEffect, useRef, useState } from "react";

/**
 * One timeline drives the whole landing animation: the active chapter, the walking agents, the document transfers and the stage
 * indicators all derive from this single position. It advances by itself, loops, and can be paused, resumed, replayed or moved by hand.
 * `durations[i]` is how long chapter i lasts in ms. Frames are driven by requestAnimationFrame, which the browser stops in hidden tabs,
 * and large gaps are clamped, so a returning tab continues instead of jumping ahead.
 */
export function useTimeline(durations: number[], autoplay: boolean) {
  const [chapter, setChapter] = useState(0);
  const [playing, setPlaying] = useState(autoplay);
  const [run, setRun] = useState(0);       // bumps on every restart, wrap or seek so one-shot animations replay
  const [cycles, setCycles] = useState(0); // completed loops, for diagnostics
  const elapsed = useRef(0);
  const current = useRef(0);
  const starts = useRef<number[]>([]);
  const total = durations.reduce((a, b) => a + b, 0);
  starts.current = durations.map((_, i) => durations.slice(0, i).reduce((a, b) => a + b, 0));

  useEffect(() => {
    if (!playing) return;
    let raf = 0;
    let last = performance.now();
    const tick = (now: number) => {
      const dt = Math.min(Math.max(now - last, 0), 100);
      last = now;
      const next = elapsed.current + dt;
      const wrapped = next >= total;
      elapsed.current = wrapped ? next - total : next;
      let c = 0;
      while (c < durations.length - 1 && elapsed.current >= starts.current[c + 1]) c++;
      if (wrapped) { setCycles((n) => n + 1); setRun((n) => n + 1); }
      if (c !== current.current) { current.current = c; setChapter(c); if (!wrapped) setRun((n) => n + 1); }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [playing, total]);

  const seek = useCallback((i: number) => { elapsed.current = starts.current[i] ?? 0; current.current = i; setChapter(i); setRun((n) => n + 1); }, []);
  const toggle = useCallback(() => setPlaying((p) => !p), []);
  const replay = useCallback(() => { seek(0); setPlaying(true); }, [seek]);
  return { chapter, playing, run, cycles, seek, toggle, replay };
}
