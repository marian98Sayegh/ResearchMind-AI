import { AgentIcon, AGENTS } from "../../components/agents";
import { STAGES } from "../../components/pipeline";
import { href } from "../../lib/route";

const STEPS: [string, string][] = [
  ["Create a project", "State your research question and scope, choose the free sources, and set limits: how many papers, how many per day, and your time zone."],
  ["Approve the plan", "Nothing runs until you approve the plan. The budget starts at $0 on local models; a paid model needs its own explicit approval."],
  ["Run it, or let it run daily", "Start a run yourself, or enable the optional daily schedule. The server enforces your caps and stopping criteria."],
  ["Watch the team work", "Follow each agent's tasks, model, tokens and cost. An interrupted run resumes from its last checkpoint."],
  ["Read the verified report", "Findings appear only with citations and source links. Rejected claims are counted, and contradictions are shown side by side."],
];
const STAGE_TEXT: Record<string, string> = {
  research: "Searches the free sources you approved and queues candidate papers within your daily cap.",
  analysis: "Reads each accepted paper (titles and abstracts today) and extracts claims with verbatim quotes.",
  verification: "Checks the quote and numbers in code, then a model judges whether the evidence supports the claim.",
  comparison: "Groups claims that say the same thing and flags candidate contradictions for you to judge.",
  critic: "Challenges over-general or weakly supported claims.",
  synthesis: "Writes the report from verified claims only, each with its citations.",
  evaluation: "Scores runs against a human-labeled benchmark and proposes improvements that need your approval.",
};

export function How() {
  return (
    <div className="prose">
      <h1>How it works</h1>
      <p className="lead">From a question to a verified report, in five steps.</p>
      <ol className="steps2">{STEPS.map(([t, d], i) => <li key={t}><span className="n">{i + 1}</span><div><h2>{t}</h2><p>{d}</p></div></li>)}</ol>
      <h2 className="sec">What happens in a run</h2>
      <p className="lead">Seven stages, in order. Each is handled by a dedicated agent.</p>
      <ol className="stages2">{STAGES.map((s) => <li key={s.key} style={{ ["--agent" as string]: AGENTS.find((a) => a.id === s.agents[0])?.color }}>
        <span className="ic">{s.agents.map((a) => <AgentIcon key={a} id={a} size={16} tile />)}</span><div><h3>{s.label}</h3><p>{STAGE_TEXT[s.key]}</p></div></li>)}</ol>
      <p className="next"><a href={href("agents")}>Meet the agents →</a></p>
    </div>
  );
}
