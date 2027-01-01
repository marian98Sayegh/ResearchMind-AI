import { useState } from "react";
import { LabScene, CHAPTERS, focusX } from "../../components/labscene";
import { DUTIES } from "../../components/duties";
import { agentDef } from "../../components/agents";
import { href } from "../../lib/route";
import { publicDemo } from "../../lib/config";
import { useTimeline } from "../../lib/timeline";

const reduced = () => typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
/** Intro, then the seven chapters of the journey. The whole cycle is about 40 s and then loops. */
export const DURATIONS = [1800, ...CHAPTERS.map(() => 5500)];

export function Home() {
  // Starts by itself. With reduced motion it waits at the first frame until the reader presses Play or picks a chapter.
  const tl = useTimeline(DURATIONS, !reduced());
  const ch = tl.chapter;
  const [pinned, setPinned] = useState<string | null>(null);
  const [hover, setHover] = useState<string | null>(null);
  const pick = (id: string, pin: boolean) => { if (pin) setPinned((p) => (p === id ? null : id)); else setHover(id); };
  const shown = hover ?? pinned;
  const a = shown ? agentDef(shown) : null;
  const chapter = ch > 0 ? CHAPTERS[ch - 1] : null;

  return (
    <div className={`home ${tl.playing ? "" : "paused"}`} data-cycle={tl.cycles} data-playing={tl.playing} style={{ ["--camx" as string]: `${Math.max(0, Math.min(58.3, (focusX(ch) / 1200 - 0.2083) * 100)).toFixed(1)}%` }}>
      <section className="home-text" aria-labelledby="h1">
        <h1 id="h1">Your Intelligent Research Team, <em>Working</em> Around the Clock.</h1>
        <p className="lead">Nine specialised agents find papers, check every claim against its source, and write a cited report. On your machine, at $0 by default.</p>
        {publicDemo()
          ? <><p className="endlinks"><a className="cta" href={href("demo")}>Explore Demo</a><a className="quiet" href={href("login")}>Launch Workspace</a></p>
            <p className="muted demo-note">The demo is a read-only project made of synthetic data. No sign-up needed.</p></>
          : <a className="cta" href={href("login")}>Launch Workspace</a>}
      </section>

      <div className="journey">
        <div className="stage">
          <div className="scenewrap" onMouseLeave={() => setHover(null)}><LabScene chapter={ch} run={tl.run} selected={pinned} onPick={pick} /></div>
          <div className="caption" aria-live="off" style={{ ["--agent" as string]: a?.color ?? "#67e8f9" }}>
            {a ? <p><strong>{a.label}</strong> <span>{DUTIES[a.id]}</span></p>
              : chapter ? <p><span className="kicker">{ch} of {CHAPTERS.length}</span> <strong>{chapter.title}</strong> <span>{chapter.text}</span></p>
              : <p><span>One paper, seven chapters, nine agents. Watch it travel, or hover a character to see what it does.</span></p>}
          </div>
          <div className="stagebar">
            <ol className="dots" aria-label="Journey chapters">{CHAPTERS.map((c, i) => <li key={c.title}><button className={ch === i + 1 ? "on" : ""} aria-current={ch === i + 1 ? "step" : undefined} aria-label={`Chapter ${i + 1} of ${CHAPTERS.length}: ${c.title}`} onClick={() => tl.seek(i + 1)}><span /></button></li>)}</ol>
            <span className="illus">Illustration of the team's roles, not a live project.</span>
            <span className="controls">
              <button className="textbtn" aria-pressed={!tl.playing} onClick={tl.toggle}>{tl.playing ? "Pause animation" : "Play animation"}</button>
              <button className="textbtn" onClick={tl.replay}>Replay</button>
            </span>
          </div>
          <p className="sr-only" role="status">{chapter ? `Chapter ${ch} of ${CHAPTERS.length}: ${chapter.title}` : "Introduction"}</p>
        </div>
      </div>

      <section className="home-end">
        <p className="lead">Every claim in a report traces back to a quote and a source.</p>
        <p className="endlinks">{publicDemo() && <a className="cta" href={href("demo")}>Explore Demo</a>}<a className={publicDemo() ? "quiet" : "cta"} href={href("login")}>Launch Workspace</a><a className="quiet" href={href("how")}>How it works →</a></p>
      </section>
    </div>
  );
}
