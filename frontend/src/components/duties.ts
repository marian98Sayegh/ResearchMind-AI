/** What each agent is responsible for. Plain statements of how the system is designed to work; no figures. */
export const DUTIES: Record<string, string> = {
  research: "Searches the free scholarly sources named in the approved plan, removes duplicates and queues candidate papers within the daily cap.",
  analysis: "Reads each accepted paper (titles and abstracts today) and extracts claims, each with a verbatim quote.",
  verification: "Checks every claim against its evidence: the quote must really occur and numbers must match, then a model judges support. Failed claims never reach the report.",
  redundancy: "Finds claims from different papers that say the same thing, so repeated wording is not counted as independent replication.",
  contradiction: "Flags candidate contradictions between verified claims. They are kept side by side for human review, not resolved.",
  critic: "Challenges weak, over-general or unsupported claims before they can reach the report.",
  synthesis: "Assembles the report only from verified claims; every statement carries citations back to its evidence.",
  evaluation: "Scores runs against a human-labeled benchmark and records the result.",
  optimization: "Proposes improvements to prompts and settings. Nothing changes without human approval.",
};
