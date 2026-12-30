import { AGENTS, AgentIcon } from "../../components/agents";
import { DUTIES } from "../../components/duties";
import { Mini } from "../../components/site";
import { href } from "../../lib/route";

export function Agents() {
  return (
    <div className="prose">
      <h1>Meet the agents</h1>
      <p className="lead">Nine agents, one job each. Each keeps the same icon and colour in the workspace and the Live Research Lab.</p>
      <ul className="agentlist">
        {AGENTS.map((a) => (
          <li key={a.id} style={{ ["--agent" as string]: a.color }}>
            <Mini id={a.id} />
            <div><h2><AgentIcon id={a.id} size={15} tile /> {a.label}</h2><p className="role">{a.role}</p><p>{DUTIES[a.id]}</p></div>
          </li>
        ))}
      </ul>
      <p className="next"><a href={href("about")}>About ResearchMind →</a></p>
    </div>
  );
}
