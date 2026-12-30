"""Bounded debate over a CURRENT contradiction candidate. Pure: the Debater is injected (a mock in tests; no model is wired in yet).
Rules: round 0 = independent assessments, rounds 1..cap = reassessments, never more than the plan's cap. A debate is 'resolved' only when BOTH sides
agree the difference is contextual. A side conceding it is wrong is NOT proof (needs_human_review), and unresolved disputes keep both findings and
the dissent: the system never declares a scientific winner it cannot establish."""
from __future__ import annotations
from dataclasses import dataclass
from typing import Literal, Protocol

Stance = Literal["maintain", "concede_context", "concede_wrong", "unclear"]
AGENTS = ("contradiction", "critic")  # the two sides, as stored in debate_rounds.agent_id


@dataclass(frozen=True)
class Assessment:
    stance: Stance
    reason: str


class Debater(Protocol):
    def assess(self, round_no: int, left: str, right: str, previous: list[tuple[Assessment, Assessment]]) -> tuple[Assessment, Assessment]: ...


@dataclass
class DebateOutcome:
    rounds: list[tuple[int, str, dict]]
    outcome: str  # resolved | unresolved | needs_human_review
    rationale: str
    dissent: list[dict]


def run_debate(debater: Debater | None, left: str, right: str, max_rounds: int) -> DebateOutcome:
    dissent = [{"claim": left, "position": "left finding retained"}, {"claim": right, "position": "right finding retained"}]
    if debater is None or max_rounds < 0:  # no semantic debater available: do not guess, hand it to a human with both findings intact
        return DebateOutcome([], "needs_human_review", "no debater available; both findings retained for human review", dissent)
    history: list[tuple[Assessment, Assessment]] = []
    rounds: list[tuple[int, str, dict]] = []
    for n in range(0, max_rounds + 1):
        pair = debater.assess(n, left, right, history)
        history.append(pair)
        rounds += [(n, AGENTS[0], {"stance": pair[0].stance, "reason": pair[0].reason}), (n, AGENTS[1], {"stance": pair[1].stance, "reason": pair[1].reason})]
        stances = {pair[0].stance, pair[1].stance}
        if stances == {"concede_context"}:
            return DebateOutcome(rounds, "resolved", "both sides agree the difference is contextual (not a true contradiction)", dissent)
        if "concede_wrong" in stances:
            return DebateOutcome(rounds, "needs_human_review", "a side conceded, but a concession is not evidence; a human must decide", dissent)
    return DebateOutcome(rounds, "unresolved", f"no agreement within the approved cap of {max_rounds} reassessment round(s); dissent retained", dissent)
