"""Stage 7: Redundancy + Contradiction detection. Pure functions over verified claims: no database, no network, no model unless a Judge is injected.

Cost design (cheapest check first):
  1. code blocking: an inverted index over content tokens yields candidate pairs; all-pairs comparison never happens
  2. code decisions: identical wording, differing context, opposing/same polarity, quantity values
  3. a Judge (semantic model) sees ONLY comparable-context borderline pairs, in one batch, capped by max_judge_calls
Nothing is ever deleted or merged away: every input claim stays reachable, minority findings and context differences are kept as relations,
and a pair whose comparability is unknown is marked AMBIGUOUS / INSUFFICIENT_COMPARABILITY instead of being forced into a merge or a contradiction."""
from __future__ import annotations
import re
from collections import defaultdict
from dataclasses import dataclass, field
from itertools import combinations
from typing import Callable, Iterable, Protocol
from uuid import UUID
from .contracts import CONTRADICTION_TYPES, REDUNDANCY_TYPES, Claim, ContradictionPayload, RedundancyPayload, Relation, _norm_ws

_STOP = frozenset("a an and are as at be by for from has have in into is it its of on or that the their this to was were which with we our than then thus "
                  "also can may using use used based both while when over under between across among within without".split())
_POS = frozenset("increase increases increased improve improves improved improving outperform outperforms outperformed higher gain gains better raise raises "
                 "raised rise rises rose enhance enhances enhanced boost boosts boosted benefit benefits help helps helped".split())
_NEG = frozenset("decrease decreases decreased reduce reduces reduced worsen worsens worsened underperform underperforms underperformed lower worse drop "
                 "drops dropped degrade degrades degraded harm harms harmed hurt hurts suppress suppresses suppressed".split())
_NEGATION = re.compile(r"\b(not|no|never|fails? to|failed to|cannot|can't|without|neither|nor|does not|do not|did not)\b", re.I)
_WORD = re.compile(r"[a-z0-9][a-z0-9.\-]*")
IDENTICAL, STRONG, BORDERLINE = 1.0, 0.8, 0.5  # token-overlap (Jaccard) bands; informational until calibrated on a labeled set


def _stem(w: str) -> str:
    return w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w


def tokens(statement: str) -> frozenset[str]:
    """Topical tokens only: stop words and direction words are removed so 'X improves Y' and 'X worsens Y' share a topic."""
    return frozenset(_stem(w) for w in _WORD.findall(statement.lower()) if w not in _STOP and w not in _POS and w not in _NEG and len(w) > 2)


def polarity(statement: str) -> int:
    """+1 / -1 / 0 (unknown). A negation flips the direction word it governs, which is crude on purpose: unclear cases go to review."""
    words = _WORD.findall(statement.lower())
    p = sum(1 for w in words if w in _POS) - sum(1 for w in words if w in _NEG)
    p = (p > 0) - (p < 0)
    return -p if p and _NEGATION.search(statement) else p


@dataclass(frozen=True)
class JudgeQuery:
    handle: str  # "P1", "P2", ...
    left: str
    right: str
    context: dict[str, str]


@dataclass(frozen=True)
class JudgeAnswer:
    handle: str
    relation_type: str
    rationale: str


class Judge(Protocol):
    def assess(self, queries: list[JudgeQuery]) -> list[JudgeAnswer]: ...


@dataclass
class ClaimGroup:
    representative: UUID
    members: list[UUID]
    papers: list[UUID]
    retained_conditions: list[str]
    replicated: bool = False  # True only if a structured replication test passed; similar wording alone never sets it


@dataclass
class Comparison:
    redundancy: RedundancyPayload
    contradiction: ContradictionPayload
    groups: list[ClaimGroup]
    ungrouped: list[UUID]
    stats: dict = field(default_factory=dict)


def _context(a: Claim, b: Claim) -> tuple[dict[str, str], list[str], list[str], int]:
    """(per-field comparison, fields that differ, fields only ONE claim states, number of fields both state).
    Two claims are comparable only if they share a field, no shared field differs, and neither states a field the other omits."""
    cmp, diff, missing, shared = {}, [], [], 0
    for k in sorted(set(a.context) | set(b.context)):
        x, y = (a.context.get(k) or "").strip(), (b.context.get(k) or "").strip()
        if x and y:
            shared += 1
            if _norm_ws(x).lower() != _norm_ws(y).lower():
                diff.append(k)
        elif x or y:
            missing.append(k)
        cmp[k] = f"{x or '(not stated)'} | {y or '(not stated)'}"
    return cmp, diff, missing, shared


def _same_quantity(a: Claim, b: Claim) -> bool:
    """Structured replication evidence: both claims report the same named quantity, unit and value."""
    qa = {(q.name.lower(), q.unit.lower(), q.value) for q in a.quantities}
    return any((q.name.lower(), q.unit.lower(), q.value) in qa for q in b.quantities)


def _quantity_conflict(a: Claim, b: Claim) -> bool:
    qa = {(q.name.lower(), q.unit.lower()): q.value for q in a.quantities}
    return any(k in qa and abs(qa[k] - q.value) > 1e-9 for q in b.quantities for k in [(q.name.lower(), q.unit.lower())])


def candidate_pairs(claims: list[Claim], extra: Iterable[tuple[UUID, UUID]] = (), min_shared: int = 2) -> set[tuple[int, int]]:
    """Pairs sharing >= min_shared topical tokens, found through an inverted index (no all-pairs scan). `extra` takes nearest-neighbour
    pairs from an embedding search, if the caller has one."""
    toks = [tokens(c.statement) for c in claims]
    index: dict[str, list[int]] = defaultdict(list)
    for i, t in enumerate(toks):
        for w in t:
            index[w].append(i)
    counts: dict[tuple[int, int], int] = defaultdict(int)
    for ids in index.values():
        if len(claims) >= 10 and len(ids) > len(claims) / 2:  # boilerplate shared by most claims links everything to everything
            continue
        for i, j in combinations(ids, 2):
            counts[(i, j)] += 1
    out = {p for p, n in counts.items() if n >= min_shared}
    pos = {c.claim_id: i for i, c in enumerate(claims)}
    for a, b in extra:
        if a in pos and b in pos and a != b:
            out.add(tuple(sorted((pos[a], pos[b]))))
    return out


def compare_claims(claims: list[Claim], *, judge: Judge | None = None, max_judge_calls: int = 10, version_of: dict[UUID, UUID] | None = None,
                   extra_candidates: Iterable[tuple[UUID, UUID]] = (), skip_pairs: Iterable[frozenset] = ()) -> Comparison:
    """`claims` must already be verified (current PASS); the caller guarantees it and the controller re-checks on commit.
    version_of maps a paper id to its canonical paper (preprint/journal versions of one study): versions are never independent replication."""
    version_of = version_of or {}
    canon = lambda c: version_of.get(c.paper_id, c.paper_id)
    toks = [tokens(c.statement) for c in claims]
    pol = [polarity(c.statement) for c in claims]
    cand = candidate_pairs(claims, extra_candidates)
    skip = {frozenset(p) for p in skip_pairs}  # pairs that already have a current stored relation are reused, not recomputed
    reused = {p for p in cand if frozenset((claims[p[0]].claim_id, claims[p[1]].claim_id)) in skip}
    cand -= reused
    red: list[Relation] = []
    con: list[Relation] = []
    pending: list[tuple[int, int, dict]] = []  # borderline comparable pairs for the judge
    stats = {"claims": len(claims), "all_pairs": len(claims) * (len(claims) - 1) // 2, "candidates": len(cand) + len(reused), "reused_pairs": len(reused), "dropped_low_overlap": 0,
             "code_decided": 0, "judge_queried": 0, "judge_skipped_over_cap": 0, "judge_calls": 0}

    def rel(i, j, kind, why, cmp):
        (red if kind in REDUNDANCY_TYPES else con).append(Relation(left_claim_id=claims[i].claim_id, right_claim_id=claims[j].claim_id,
                                                                     relation_type=kind, rationale=why, context_comparison=cmp or {"context": "(none stated)"}))

    for i, j in sorted(cand):
        a, b = claims[i], claims[j]
        jac = len(toks[i] & toks[j]) / max(1, len(toks[i] | toks[j]))
        cmp, diff, missing, shared = _context(a, b)
        comparable = shared >= 1 and not diff and not missing
        cmp = cmp | {"token_overlap": f"{jac:.2f}", "direction": f"{pol[i]:+d} | {pol[j]:+d}"}
        same_paper = canon(a) == canon(b)
        identical = _norm_ws(a.statement).lower() == _norm_ws(b.statement).lower()
        if jac < BORDERLINE:
            stats["dropped_low_overlap"] += 1  # shares a topic only: not a relation worth storing, and never an LLM call
            continue
        stats["code_decided"] += 1
        if diff:  # contextual differences are preserved as findings, never merged and never called contradictions (even with identical wording)
            rel(i, j, "NOT_REDUNDANT", f"context differs on {', '.join(diff)}", cmp)
            rel(i, j, "CONTEXTUAL_DIFFERENCE", f"context differs on {', '.join(diff)}; both findings kept", cmp)
        elif not comparable:  # missing context: wording, even identical wording, proves nothing
            why = (f"context not stated by both claims ({', '.join(missing)})" if missing else "no shared context field to compare")
            rel(i, j, "AMBIGUOUS", why + "; claims kept separate", cmp)
            if identical or (pol[i] and pol[j] and pol[i] != pol[j]):
                rel(i, j, "INSUFFICIENT_COMPARABILITY", why + "; not merged and not a contradiction", cmp)
        elif identical:
            rel(i, j, "IDENTICAL_WORDING", "identical statements in identical context (code check)", cmp)
            if not same_paper:
                rel(i, j, "AGREEMENT", "identical statements from different papers", cmp)
        elif same_paper:
            rel(i, j, "PARAPHRASE" if jac >= STRONG else "PARTIAL_OVERLAP", "same study (or versions of one study): not independent", cmp)
        elif pol[i] and pol[j] and pol[i] != pol[j]:
            rel(i, j, "DIRECT_CONTRADICTION", "candidate: opposite direction, comparable context; requires review", cmp)
            rel(i, j, "NOT_REDUNDANT", "opposite findings are not duplicates", cmp)
        elif jac >= STRONG and pol[i] == pol[j]:
            if _quantity_conflict(a, b):
                rel(i, j, "PARTIAL_OVERLAP", "same finding, different reported values: both kept", cmp)
                rel(i, j, "AGREEMENT", "same direction; reported values differ", cmp)
            elif pol[i] and shared >= 2 and _same_quantity(a, b):  # replication needs structure (same quantity, 2+ shared context fields), never wording alone
                rel(i, j, "INDEPENDENT_REPLICATION", "same finding, same quantity, same context, independent papers", cmp)
                rel(i, j, "AGREEMENT", "same direction in comparable context", cmp)
            else:
                rel(i, j, "PARAPHRASE", "similar wording and context; independent replication is NOT established (no matching reported quantity)", cmp)
                rel(i, j, "AGREEMENT", "same direction in comparable context", cmp)
        else:
            stats["code_decided"] -= 1
            pending.append((i, j, cmp))

    if pending:
        batch, skipped = pending[:max_judge_calls] if judge else [], pending[max_judge_calls:] if judge else pending
        for i, j, cmp in skipped:
            rel(i, j, "AMBIGUOUS", "borderline overlap; no semantic review available (kept separate)", cmp)
        stats["judge_skipped_over_cap"] = len(skipped) if judge else 0
        if batch:
            stats["judge_queried"], stats["judge_calls"] = len(batch), 1
            answers = {x.handle: x for x in judge.assess([JudgeQuery(f"P{n}", claims[i].statement, claims[j].statement, cmp) for n, (i, j, cmp) in enumerate(batch)])}
            for n, (i, j, cmp) in enumerate(batch):
                ans = answers.get(f"P{n}")
                kind = ans.relation_type if ans else "AMBIGUOUS"
                if kind in ("IDENTICAL_WORDING", "INDEPENDENT_REPLICATION") or kind not in REDUNDANCY_TYPES | CONTRADICTION_TYPES:
                    kind = "AMBIGUOUS"  # a judge may soften or refine, never claim code-only or replication labels
                why = (ans.rationale if ans and ans.rationale.strip() else "judge gave no rationale") + " (semantic review)"
                rel(i, j, kind, why, cmp)

    groups, ungrouped = group_claims(claims, [(r.relation_type, r.left_claim_id, r.right_claim_id) for r in red], version_of)
    contested = any(r.relation_type == "DIRECT_CONTRADICTION" for r in con)
    stats["relations"] = len(red) + len(con)
    note = (f"{len(groups)} group(s) of equivalent findings: cite each independent paper, keep unique conditions." if groups else "No equivalent findings to merge.")
    if contested:
        note += " Opposing findings exist: present both, do not merge."
    return Comparison(RedundancyPayload(kind="redundancy", relations=red, synthesis_recommendation=note),
                      ContradictionPayload(kind="contradiction", relations=con, dispute_requires_review=contested), groups, ungrouped, stats)


def group_claims(claims: list[Claim], edges: Iterable[tuple[str, UUID, UUID]], version_of: dict[UUID, UUID] | None = None) -> tuple[list[ClaimGroup], list[UUID]]:
    """Union only same-finding edges (type, left, right). A group holding opposing directions is refused (members stay ungrouped, relations kept).
    Usable on freshly computed relations and on relations read back from the database."""
    version_of = version_of or {}
    pol = [polarity(c.statement) for c in claims]
    idx = {c.claim_id: n for n, c in enumerate(claims)}
    edges = [e for e in edges if e[1] in idx and e[2] in idx]
    parent = list(range(len(claims)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for kind, left, right in edges:
        if kind in ("IDENTICAL_WORDING", "PARAPHRASE", "INDEPENDENT_REPLICATION"):
            parent[find(idx[left])] = find(idx[right])
    buckets: dict[int, list[int]] = defaultdict(list)
    for n in range(len(claims)):
        buckets[find(n)].append(n)
    groups, ungrouped = [], []
    for members in buckets.values():
        signs = {pol[n] for n in members if pol[n]}
        if len(members) < 2 or len(signs) > 1:
            ungrouped += [claims[n].claim_id for n in members]
            continue
        rep = min(members, key=lambda n: (-len(claims[n].limitations), str(claims[n].claim_id)))  # prefer the claim that states caveats
        conds = sorted({x for n in members for x in claims[n].limitations} | {f"{k}={v}" for n in members for k, v in claims[n].context.items() if v})
        groups.append(ClaimGroup(claims[rep].claim_id, sorted((claims[n].claim_id for n in members), key=str),
                                 sorted({version_of.get(claims[n].paper_id, claims[n].paper_id) for n in members}, key=str), conds,
                                 replicated=any(k == "INDEPENDENT_REPLICATION" and idx[l] in members and idx[r_] in members for k, l, r_ in edges)))
    return sorted(groups, key=lambda g: str(g.representative)), sorted(ungrouped, key=str)


@dataclass(frozen=True)
class ContradictionGroup:
    """One contradiction as a reader sees it. Several relations that pair the SAME two findings (identical wording AND identical context on each
    side, e.g. the same sentence reported by two papers, or a pair stored in both orientations) are presented once, with EVERY claim, paper and
    relation kept. Nothing is merged or dropped in the database: only the presentation is grouped."""
    pair_id: str             # canonical: lowest claim id on each side, sides ordered by content, so (A,B) and (B,A) give the same id
    relation_ids: list
    left_claims: list        # every claim on the first side, sorted by id
    right_claims: list


def group_contradictions(edges: Iterable[tuple], content_key: Callable[[UUID], tuple]) -> list[ContradictionGroup]:
    """edges = (relation_id, left_claim_id, right_claim_id); content_key(claim_id) -> hashable (normalised statement, canonical context)."""
    groups: dict[tuple, dict] = {}
    for rel, a, b in edges:
        ka, kb = content_key(a), content_key(b)
        if repr(ka) > repr(kb):
            a, b, ka, kb = b, a, kb, ka
        g = groups.setdefault((repr(ka), repr(kb)), {"rel": set(), "l": set(), "r": set()})
        g["rel"].add(rel)
        g["l"].add(a)
        g["r"].add(b)
    out = []
    for g in groups.values():
        left, right = sorted(g["l"], key=str), sorted(g["r"], key=str)
        out.append(ContradictionGroup(f"{left[0]}:{right[0]}", sorted(g["rel"], key=str), left, right))
    return sorted(out, key=lambda x: x.pair_id)


def claim_content_key(statement: str, context: dict) -> tuple:
    import json
    return (_norm_ws(statement).lower(), json.dumps(context or {}, sort_keys=True, ensure_ascii=False))
