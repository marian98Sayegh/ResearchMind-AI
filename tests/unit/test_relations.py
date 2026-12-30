"""Stage 7 (redundancy + contradiction) on mocked claims: no database, no network, no model. A recording fake Judge proves how often the
semantic step is reached. Skill acceptance cases (skills/redundancy, skills/contradiction) are encoded below."""
from uuid import UUID, uuid4
import pytest
from backend.researchmind.contracts import Claim, Quantity
from backend.researchmind.relations import Judge, JudgeAnswer, JudgeQuery, candidate_pairs, compare_claims, polarity, tokens

IMPROVES = "Majority voting improves reasoning accuracy on SyntheticMath for debate agents"
CTX = {"dataset": "SyntheticMath", "metric": "accuracy"}


def mk(statement, paper=None, ctx=CTX, limitations=(), quantities=(), n=None):
    return Claim(claim_id=UUID(int=n) if n else uuid4(), paper_id=paper or uuid4(), statement=statement, claim_kind="author_report", evidence_ids=[uuid4()],
                 context=dict(ctx), limitations=list(limitations), uncertainty="u", quote="q", quantities=list(quantities))


class FakeJudge:
    def __init__(self, kind="PARTIAL_OVERLAP"):
        self.kind, self.calls, self.seen = kind, 0, []

    def assess(self, queries: list[JudgeQuery]):
        self.calls += 1
        self.seen += queries
        return [JudgeAnswer(q.handle, self.kind, "fake judge") for q in queries]


def kinds(cmp):
    return sorted(r.relation_type for r in cmp.redundancy.relations + cmp.contradiction.relations)


def test_identical_wording_is_decided_by_code_and_grouped():
    a, b = mk(IMPROVES), mk(IMPROVES)
    j = FakeJudge()
    c = compare_claims([a, b], judge=j)
    assert kinds(c) == ["AGREEMENT", "IDENTICAL_WORDING"] and j.calls == 0
    assert len(c.groups) == 1 and len(c.groups[0].papers) == 2


def test_similar_wording_from_two_papers_is_not_independent_replication():
    a, b = mk(IMPROVES), mk(IMPROVES + " significantly")
    c = compare_claims([a, b])
    assert "INDEPENDENT_REPLICATION" not in kinds(c) and {"PARAPHRASE", "AGREEMENT"} == set(kinds(c))
    assert len(c.groups) == 1 and not c.groups[0].replicated and len(c.groups[0].papers) == 2


def test_replication_needs_a_matching_quantity_and_two_shared_context_fields():
    q = lambda: [Quantity(name="accuracy", value=80, unit="%", raw_text="80%")]
    a, b = mk(IMPROVES, quantities=q()), mk(IMPROVES + " significantly", quantities=q())
    c = compare_claims([a, b])
    assert "INDEPENDENT_REPLICATION" in kinds(c) and c.groups[0].replicated and len(c.groups[0].papers) == 2
    one_field = {"dataset": "SyntheticMath"}  # only one shared context field: not enough structure
    assert "INDEPENDENT_REPLICATION" not in kinds(compare_claims([mk(IMPROVES, ctx=one_field, quantities=q()), mk(IMPROVES + " significantly", ctx=one_field, quantities=q())]))


@pytest.mark.parametrize("ctx_a, ctx_b, expected", [
    (CTX, {"dataset": "MATH", "metric": "accuracy"}, {"CONTEXTUAL_DIFFERENCE", "NOT_REDUNDANT"}),   # incompatible context
    ({}, {}, {"AMBIGUOUS", "INSUFFICIENT_COMPARABILITY"}),                                          # both missing
    (CTX, {"dataset": "SyntheticMath"}, {"AMBIGUOUS", "INSUFFICIENT_COMPARABILITY"}),                        # one side omits a field the other states
])
def test_identical_wording_is_never_merged_across_incompatible_or_missing_context(ctx_a, ctx_b, expected):
    c = compare_claims([mk(IMPROVES, ctx=ctx_a), mk(IMPROVES, ctx=ctx_b)])
    assert set(kinds(c)) == expected and not c.groups and "IDENTICAL_WORDING" not in kinds(c)


def test_pairs_with_a_current_stored_relation_are_reused_not_recomputed():
    a, b, d = mk(IMPROVES), mk(IMPROVES + " significantly"), mk(IMPROVES.replace("improves", "worsens"))
    first = compare_claims([a, b, d])
    again = compare_claims([a, b, d], skip_pairs=[frozenset((a.claim_id, b.claim_id)), frozenset((a.claim_id, d.claim_id)), frozenset((b.claim_id, d.claim_id))])
    assert again.stats["reused_pairs"] == first.stats["candidates"] and not again.redundancy.relations and not again.contradiction.relations


def test_versions_of_one_study_are_not_independent_replication():
    p1, p2 = uuid4(), uuid4()
    a, b = mk(IMPROVES, paper=p1), mk(IMPROVES + " significantly", paper=p2)
    c = compare_claims([a, b], version_of={p2: p1})
    assert "INDEPENDENT_REPLICATION" not in kinds(c) and "PARAPHRASE" in kinds(c) and len(c.groups[0].papers) == 1


def test_same_topic_different_metric_is_not_merged_even_though_wording_is_close():
    a, b = mk(IMPROVES), mk(IMPROVES.replace("accuracy", "accuracy") + " significantly", ctx={"dataset": "SyntheticMath", "metric": "F1"})
    c = compare_claims([a, b])
    assert kinds(c) == ["CONTEXTUAL_DIFFERENCE", "NOT_REDUNDANT"] and not c.groups and set(c.ungrouped) == {a.claim_id, b.claim_id}


def test_opposite_direction_in_comparable_context_is_a_flagged_candidate_contradiction_not_a_duplicate():
    a, b = mk(IMPROVES), mk(IMPROVES.replace("improves", "worsens"))
    c = compare_claims([a, b])
    assert "DIRECT_CONTRADICTION" in kinds(c) and "NOT_REDUNDANT" in kinds(c) and c.contradiction.dispute_requires_review and not c.groups


def test_opposite_direction_in_a_different_dataset_is_contextual_not_contradiction():
    c = compare_claims([mk(IMPROVES), mk(IMPROVES.replace("improves", "worsens"), ctx={"dataset": "MATH", "metric": "accuracy"})])
    assert "DIRECT_CONTRADICTION" not in kinds(c) and "CONTEXTUAL_DIFFERENCE" in kinds(c)


def test_opposite_wording_without_a_shared_context_field_is_insufficient_comparability():
    c = compare_claims([mk(IMPROVES, ctx={}), mk(IMPROVES.replace("improves", "worsens"), ctx={})])
    assert "DIRECT_CONTRADICTION" not in kinds(c) and {"AMBIGUOUS", "INSUFFICIENT_COMPARABILITY"} <= set(kinds(c)) and not c.groups


def test_same_direction_different_reported_values_keep_both_values():
    q = lambda v: [Quantity(name="accuracy", value=v, unit="%", raw_text=f"{v}%")]
    c = compare_claims([mk(IMPROVES, quantities=q(80)), mk(IMPROVES + " significantly", quantities=q(60))])
    assert "PARTIAL_OVERLAP" in kinds(c) and "INDEPENDENT_REPLICATION" not in kinds(c) and not c.groups


def test_the_caveat_and_every_unique_condition_survive_grouping():
    a, b = mk(IMPROVES), mk(IMPROVES + " significantly", limitations=["only 3 seeds"], ctx=CTX | {"model": None})
    g = compare_claims([a, b]).groups[0]
    assert g.representative == b.claim_id and "only 3 seeds" in g.retained_conditions and "dataset=SyntheticMath" in g.retained_conditions


def test_a_minority_finding_is_never_absorbed():
    maj = [mk(IMPROVES), mk(IMPROVES + " significantly")]
    minority = mk(IMPROVES.replace("improves", "worsens"))
    c = compare_claims(maj + [minority])
    accounted = {m for g in c.groups for m in g.members} | set(c.ungrouped)
    assert accounted == {x.claim_id for x in maj + [minority]} and minority.claim_id in c.ungrouped
    assert any(minority.claim_id in (r.left_claim_id, r.right_claim_id) and r.relation_type == "DIRECT_CONTRADICTION" for r in c.contradiction.relations)


def test_a_group_that_would_hold_opposing_directions_is_refused():
    a, b = mk(IMPROVES), mk(IMPROVES.replace("improves", "worsens"))
    glue = mk(IMPROVES.replace("improves", "has"))  # no direction word: bridges both
    c = compare_claims([a, glue, b])
    assert all(not ({a.claim_id, b.claim_id} <= set(g.members)) for g in c.groups)


# ---- cost: deterministic filtering before any semantic call
def test_unrelated_claims_generate_no_candidates_and_no_judge_calls():
    topics = ["quantum error correction thresholds", "coral reef bleaching rates", "protein folding energy landscapes", "urban heat island mitigation",
              "medieval grain prices", "neutron star mergers", "bee colony collapse", "tokamak plasma confinement"]
    claims = [mk(f"{t} varies with sample {n}", ctx={}) for n, t in enumerate(topics * 4)]
    j = FakeJudge()
    c = compare_claims(claims, judge=j)
    assert c.stats["all_pairs"] == 496 and c.stats["candidates"] <= 48 and j.calls == 0


def test_borderline_pairs_go_to_the_judge_in_one_capped_batch_and_the_rest_stay_ambiguous():
    border = "Majority voting improves reasoning accuracy for debate agents on math benchmarks"
    claims = [mk(IMPROVES, ctx={"metric": "accuracy"})] + [mk(border + f" variant{n}", ctx={"metric": "accuracy"}) for n in range(4)]
    j = FakeJudge("COMPLEMENTARY")
    c = compare_claims(claims, judge=j, max_judge_calls=2)
    assert j.calls == 1 and len(j.seen) == 2 and c.stats["judge_skipped_over_cap"] >= 1
    assert "AMBIGUOUS" in kinds(c) and "COMPLEMENTARY" in kinds(c)


def test_without_a_judge_borderline_pairs_are_ambiguous_and_nothing_is_merged():
    border = "Majority voting improves reasoning accuracy for debate agents on math benchmarks"
    c = compare_claims([mk(IMPROVES, ctx={"metric": "accuracy"}), mk(border, ctx={"metric": "accuracy"})])
    assert kinds(c) == ["AMBIGUOUS"] and not c.groups


@pytest.mark.parametrize("forbidden", ["IDENTICAL_WORDING", "INDEPENDENT_REPLICATION", "NOT_A_TYPE"])
def test_a_judge_cannot_assign_code_only_labels(forbidden):
    border = "Majority voting improves reasoning accuracy for debate agents on math benchmarks"
    c = compare_claims([mk(IMPROVES, ctx={"metric": "accuracy"}), mk(border, ctx={"metric": "accuracy"})], judge=FakeJudge(forbidden))
    assert kinds(c) == ["AMBIGUOUS"]


def test_the_judge_never_sees_pairs_with_differing_or_missing_context():
    j = FakeJudge()
    compare_claims([mk(IMPROVES), mk(IMPROVES + " significantly", ctx={"dataset": "MATH"}), mk(IMPROVES.replace("improves", "worsens"), ctx={})], judge=j)
    assert j.calls == 0


def test_same_input_gives_the_same_output():
    cl = [mk(IMPROVES, n=1), mk(IMPROVES + " significantly", n=2), mk(IMPROVES.replace("improves", "worsens"), n=3)]
    assert {(r.left_claim_id, r.right_claim_id, r.relation_type) for r in compare_claims(cl).contradiction.relations} == \
        {(r.left_claim_id, r.right_claim_id, r.relation_type) for r in compare_claims(list(reversed(cl))).contradiction.relations}
    assert compare_claims(cl).stats == compare_claims(cl).stats


def test_tokens_and_polarity_basics():
    assert tokens("X improves Y") == tokens("X worsens Y")
    assert polarity("it improves") == 1 and polarity("it worsens") == -1 and polarity("it does not improve it") == -1 and polarity("it exists") == 0
