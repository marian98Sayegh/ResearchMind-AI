import { href } from "../../lib/route";

const FEATURES: [string, string][] = [
  ["Autonomous research", "A scheduled daily run can work through your queue within the plan, caps and budget you approved, and resume after interruptions."],
  ["Persistent memory", "Papers, claims, evidence, verdicts and reports live in your own PostgreSQL database, so each run builds on the last and unchanged work is not repeated."],
  ["Evidence verification", "Every claim carries a verbatim quote. The quote and its numbers are checked in code before a model judges support. Failed claims never become findings."],
  ["Contradiction detection", "Papers that disagree are flagged as candidates and kept side by side with their evidence. The system does not decide which is right."],
  ["Budget control", "Local models at $0 are the default. Paid providers need explicit approval and a spending limit, and the system never silently switches to one."],
];
const MODELS: [string, string][] = [
  ["Local", "Runs on your machine through Ollama. This is the default. Your papers and claims stay on your computer, and a run costs nothing, though local models are slower and less capable than large cloud models."],
  ["Cloud", "Paid providers you approve yourself, with a budget limit. API keys are held by the backend, never in the browser. Cloud routing has been tested with mock providers only."],
  ["Hybrid", "Choose a model per agent, for example a small local model for reading and a stronger one for verification. Every change needs your approval."],
];
const CAN = ["Search free scholarly sources and queue papers within your daily cap", "Extract claims with verbatim quotes and check them against the source text", "Keep failed claims out of the report", "Flag candidate contradictions and repeated wording across papers", "Resume interrupted runs and track tokens and cost per agent", "Run on a daily schedule when you enable it"];
const CANNOT = ["Read full papers: analysis uses titles and abstracts today", "Search paywalled or paid databases", "Claim a measured accuracy: the labeled benchmark is still too small", "Settle contradictions or prove independent replication", "Replace expert review: treat reports as a screening aid", "Serve several users: it is a single-operator workspace"];

export function About() {
  return (
    <div className="prose">
      <h1>About ResearchMind</h1>
      <p className="lead">ResearchMind is an early research tool that reads the literature for you and shows its evidence. We would rather say where it falls short than overpromise.</p>
      <h2 className="sec">What it is built around</h2>
      <dl className="defs">{FEATURES.map(([t, d]) => <div key={t}><dt>{t}</dt><dd>{d}</dd></div>)}</dl>
      <h2 className="sec">Local, Cloud or Hybrid</h2>
      <dl className="defs">{MODELS.map(([t, d]) => <div key={t}><dt>{t}</dt><dd>{d}</dd></div>)}</dl>
      <h2 className="sec">Capabilities and limits</h2>
      <div className="twocol"><div><h3>Does today</h3><ul>{CAN.map((x) => <li key={x}>{x}</li>)}</ul></div><div><h3>Does not do yet</h3><ul>{CANNOT.map((x) => <li key={x}>{x}</li>)}</ul></div></div>
      <p className="next"><a className="cta" href={href("login")}>Launch Workspace</a></p>
    </div>
  );
}
