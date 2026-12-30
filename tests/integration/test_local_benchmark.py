"""Local (Ollama) provider and the human-labeled benchmark machinery. Mocks only: no Ollama call, no network, no paid API."""
import ast
import json
import urllib.error
from pathlib import Path
import pytest
from backend.researchmind import benchmark as B
from backend.researchmind.adapters.llm import LLMProvider
from backend.researchmind.adapters.ollama import LocalModelMissing, OllamaTransport
from backend.researchmind.contracts import Plan
from backend.researchmind.local import FREE, LocalRefused, build_local_pipeline
from backend.researchmind.ports import AnalysisRequest, ProviderRejected, TransportReply
from .test_controller import OWNER, PLAN, ctl, dsn, q  # noqa: F401
from .test_pipeline import budget, n
from .test_stage5 import MockHttp, MockTransport

pytestmark = pytest.mark.db
ROOT = Path(__file__).resolve().parents[2]


def fake_ollama(paths=None, status=200, prompt_tokens=500, fail=None, models=("qwen2.5:7b",)):
    tr, paths = MockTransport(), paths if paths is not None else []

    def post(url, body, timeout):
        paths.append(url)
        if fail:
            raise fail
        if status != 200:
            return status, {}
        r = tr.complete(model=body["model"], system=body["messages"][0]["content"], user=body["messages"][1]["content"], max_tokens=1)
        return 200, {"message": {"content": r.text}, "prompt_eval_count": prompt_tokens, "eval_count": 100, "total_duration": 2_000_000_000, "done_reason": "stop"}

    def get(url, timeout):
        paths.append(url)
        return 200, {"models": [{"name": m} for m in models]}
    return OllamaTransport(post=post, get=get), paths


# ================================================================ Ollama adapter
def test_ollama_request_usage_and_free_known_cost():
    seen = []
    t = OllamaTransport(post=lambda url, body, timeout: (seen.append((url, body)), (200, {"message": {"content": "{}"}, "prompt_eval_count": 40, "eval_count": 7,
                                                                                  "total_duration": 3_000_000_000, "done_reason": "stop"}))[1])
    reply = t.complete(model="qwen2.5:7b", system="S", user="U", max_tokens=99)
    (url, body), = seen
    assert url == "http://127.0.0.1:11434/api/chat" and body["format"] == "json" and body["stream"] is False
    assert body["options"] == {"num_predict": 99, "temperature": 0.0, "num_ctx": 8192, "seed": 0}
    assert body["messages"] == [{"role": "system", "content": "S"}, {"role": "user", "content": "U"}]
    assert reply == TransportReply("{}", 40, 7, 3000, "stop")
    _, usage = LLMProvider(fake_ollama()[0], "qwen2.5:7b", FREE).analyze(AnalysisRequest("T", {"E1": "Rose by 5%."}, "p"))
    assert (usage.actual_microusd, usage.input_tokens, usage.output_tokens, usage.latency_ms) == (0, 500, 100, 2000)   # free by construction, tokens measured


@pytest.mark.parametrize("url", ["http://example.com:11434", "https://127.0.0.1:11434", "http://10.0.0.5:11434", "http://127.0.0.1.evil.example"])
def test_only_loopback_http_is_accepted(url):
    with pytest.raises(ValueError, match="local inference only"):
        OllamaTransport(url)


@pytest.mark.parametrize("kw", [dict(status=500), dict(fail=urllib.error.URLError("refused")), dict(fail=TimeoutError()), dict(prompt_tokens=8191)])
def test_local_failures_are_free_rejections_never_rerouted(kw):
    t, paths = fake_ollama(**kw)
    with pytest.raises(ProviderRejected):
        t.complete(model="m", system="s", user="u", max_tokens=10)
    assert all(p.startswith("http://127.0.0.1:11434/") for p in paths)


def test_models_are_listed_never_downloaded():
    t, paths = fake_ollama(models=("qwen2.5:7b", "llama3.2:3b"))
    t.ensure_installed("qwen2.5:7b")
    with pytest.raises(LocalModelMissing, match=r"llama3.2:3b.*Nothing was downloaded"):
        t.ensure_installed("mistral:7b")
    assert set(paths) == {"http://127.0.0.1:11434/api/tags"}


def test_no_paid_api_is_reachable_from_the_local_and_benchmark_code():
    for rel in ("backend/researchmind/local.py", "backend/researchmind/adapters/ollama.py", "backend/researchmind/benchmark.py", "scripts/benchmark.py"):
        src = (ROOT / rel).read_text(encoding="utf-8")
        mods = {m for node in ast.walk(ast.parse(src)) for m in ([node.module or ""] if isinstance(node, ast.ImportFrom) else [a.name for a in node.names] if isinstance(node, ast.Import) else [])}
        assert not any("anthropic" in m or m.endswith("pilot") for m in mods), (rel, mods)
        assert "/api/pull" not in src and "/api/create" not in src


# ================================================================ local pipeline (database, mocks)
def local_project(ctl, budget_microusd=0):
    plan = Plan(**(PLAN | {"approved_sources": ["openalex", "arxiv"], "target_papers": 5, "daily_cap": 5, "budget_microusd": budget_microusd}))
    pid = ctl.create_project(OWNER, "local", plan)
    ctl.approve_plan(OWNER, pid, 1, approve=True)
    return pid


def test_local_pipeline_runs_end_to_end_at_zero_cost_with_a_zero_budget(ctl, dsn):
    pid, (t, paths) = local_project(ctl), fake_ollama()
    res = build_local_pipeline(ctl, {}, transport=t, http=MockHttp()).run_cycle(OWNER, pid, "k1", worker_id="w")
    assert res.final_status == "committed", res
    b = budget(dsn, pid)
    assert (b["reserved_microusd"], b["confirmed_spend_microusd"], b["reconciliation_required"]) == (0, 0, False)
    assert q(dsn, "SELECT max(reservation_microusd) AS m, count(*) FILTER (WHERE state = 'settled') AS s FROM usage_events WHERE project_id = %s", (pid,))[0]["m"] == 0
    assert q(dsn, "SELECT count(*) AS n FROM usage_events WHERE project_id = %s AND input_tokens > 0", (pid,))[0]["n"] >= 5   # tokens still measured
    assert n(dsn, "report_citations", pid) == 2
    assert all(p.startswith("http://127.0.0.1:11434/") for p in paths)


def test_a_paid_budget_or_non_free_source_is_refused_before_any_work(ctl, dsn):
    t, paths = fake_ollama()
    for pid in (local_project(ctl, budget_microusd=1), ):
        with pytest.raises(LocalRefused):
            build_local_pipeline(ctl, {}, transport=t, http=MockHttp()).run_cycle(OWNER, pid, "k1", worker_id="w")
        assert q(dsn, "SELECT status FROM runs WHERE project_id = %s", (pid,))[0]["status"] == "failed"
    assert [p for p in paths if "/api/chat" in p] == []


def test_local_server_down_costs_nothing_and_never_falls_back(ctl, dsn):
    pid = local_project(ctl)
    t, paths = fake_ollama(fail=urllib.error.URLError("connection refused"))
    res = build_local_pipeline(ctl, {}, transport=t, http=MockHttp()).run_cycle(OWNER, pid, "k1", worker_id="w")
    assert res.final_status == "partial" and res.report_id is None
    b = budget(dsn, pid)
    assert (b["confirmed_spend_microusd"], b["reconciliation_required"]) == (0, False)
    assert all(p.startswith("http://127.0.0.1:11434/") for p in paths) and len(paths) > 1   # retried locally, nowhere else


# ================================================================ benchmark machinery (no database)
def item(i, claim="Accuracy rose from 70% to 80%.", quote=None, evidence="Accuracy rose from 70% to 80%. More follow-up is needed.", paper=None):
    return B.Item(f"i{i}", "openalex", paper or f"W{i}", "T", "https://example.org/p", evidence, claim, quote or claim)


def write(tmp_path, name, rows):
    p = tmp_path / name
    p.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return p


def lab(i, label="PASS", who="Dana Levi", at="2026-12-01"):
    return {"item_id": f"i{i}", "label": label, "labeler": who, "labeled_at": at}


def test_split_is_deterministic_balanced_and_grouped_by_paper():
    assert B.split_for("openalex:W1") == B.split_for("openalex:W1")
    counts = [B.split_for(f"openalex:W{i}") for i in range(400)]
    assert 150 < counts.count("calibration") < 250 and set(counts) == set(B.SPLITS)
    claims = [item(f"{p}-{c}", claim=f"claim {c}", paper=f"W{p}") for p in range(30) for c in range(3)]
    rep = B.evaluate(claims, {}, {}, min_n=1)
    for p in range(30):                                                        # no paper is ever split across calibration and held-out
        assert len({B.split_for(B.paper_key(i)) for i in claims if i.record_id == f"W{p}"}) == 1
    assert sum(r["items"] for r in rep.values()) == 90


def test_labels_must_come_from_named_humans_and_disagreements_are_kept(tmp_path):
    items = [item(i) for i in range(3)]
    ok = B.load_labels(write(tmp_path, "ok.jsonl", [lab(0), lab(1, "FAIL"), lab(1, "PASS", "Omar K"), {"item_id": "i2", "label": None}]), items)
    assert ok["i0"]["gold"] == "PASS" and ok["i1"] == {"gold": None, "labelers": ["Dana Levi", "Omar K"], "disagreement": True} and "i2" not in ok
    for bad in (lab(0, who="qwen2.5-judge"), lab(0, who="Claude"), lab(0, who=""), lab(0, at=None), lab(9), lab(0, "MAYBE")):
        with pytest.raises(ValueError):
            B.load_labels(write(tmp_path, "bad.jsonl", [bad]), items)
    with pytest.raises(ValueError, match="twice"):
        B.load_labels(write(tmp_path, "dup.jsonl", [lab(0), lab(0)]), items)
    assert B.load_labels(tmp_path / "missing.jsonl", items) == {}


def test_wilson_interval():
    lo, hi = B.wilson(0, 10)
    assert lo == 0 and hi == pytest.approx(0.2775, abs=1e-3)
    lo, hi = B.wilson(5, 10)
    assert (lo, hi) == (pytest.approx(0.2366, abs=1e-3), pytest.approx(0.7634, abs=1e-3))


def test_evaluate_reports_rates_with_denominators_or_says_insufficient():
    items = [item(i) for i in range(80)]
    gold = {f"i{i}": {"gold": "PASS" if i % 2 == 0 else "FAIL", "labelers": ["Dana"], "disagreement": False} for i in range(80)}
    gold["i1"] = {"gold": None, "labelers": ["Dana", "Omar"], "disagreement": True}
    res = {f"i{i}": {"verdict": "PASS" if (i % 2 == 0 and i != 0) or i == 3 else "FAIL", "by": "model"} for i in range(80)}
    res["i5"] = {"verdict": None, "by": "error"}
    rep = B.evaluate(items, res, gold, min_n=3)
    for sp in B.SPLITS:
        r, ids = rep[sp], [i for i in range(80) if B.split_for(f"openalex:W{i}") == sp]
        fails = [i for i in ids if i % 2 == 1 and i not in (1, 5)]
        assert r["false_pass_rate"]["n"] == len(fails) and r["false_pass_rate"]["k"] == (1 if 3 in fails else 0)
        assert r["disagreements"] == (1 if 1 in ids else 0) and r["system_errors"] == (1 if 5 in ids else 0)
    strict = B.evaluate(items, res, gold, min_n=1000)
    assert strict["heldout"]["false_pass_rate"]["status"] == "insufficient sample" and "rate" not in strict["heldout"]["false_pass_rate"]


def test_no_labels_means_no_scores(tmp_path):
    items = [item(i) for i in range(5)]
    rep = B.evaluate(items, {i.item_id: {"verdict": "PASS", "by": "model"} for i in items}, {}, min_n=1)
    text = B.render_report(rep, B.performance({}), {"model": "m", "items_sha256": "0" * 64, "min_n": 1})
    assert "No human labels exist yet" in text and "%" not in text.split("## calibration")[1].split("No human")[0].replace("95% CI", "")
    assert all(r["scored"] == 0 for r in rep.values())


def test_perturbations_are_deterministic_hard_negatives():
    assert B.perturb("Accuracy rose by 20% in the trial.") == ("Accuracy rose by 30% in the trial.", "number")
    assert B.perturb("Mortality increased in treated patients.") == ("Mortality decreased in treated patients.", "direction")
    new, kind = B.perturb("The method works.")
    assert kind == "overgeneralization" and new.startswith("The method works") and "all other populations" in new


def test_system_verdict_uses_code_first_then_the_local_model():
    t, _ = fake_ollama()
    prov = LLMProvider(t, "qwen2.5:7b", FREE)
    ungrounded = B.system_verdict(item(1, claim="Accuracy rose to 90%.", quote="rose from 70% to 90%"), prov)
    assert (ungrounded["verdict"], ungrounded["by"], ungrounded["input_tokens"]) == ("FAIL", "code", 0)    # model never asked
    grounded = B.system_verdict(item(2), prov)
    assert (grounded["verdict"], grounded["by"], grounded["output_tokens"]) == ("PASS", "model", 100)
    down, _ = fake_ollama(status=500)
    assert B.system_verdict(item(3), LLMProvider(down, "m", FREE)) == {"verdict": None, "by": "error", "rationale": "Ollama returned HTTP 500"}
    class Junk(MockTransport):
        def complete(self, **kw):
            return TransportReply("not json", 5, 5, 1)
    assert B.system_verdict(item(4), LLMProvider(Junk(), "m", FREE))["verdict"] == "NEEDS_REVIEW"


def test_ollama_receives_the_output_json_schema_so_required_fields_cannot_be_omitted():
    from backend.researchmind.ports import ModelOutputError
    seen = []

    def post(url, body, timeout):
        seen.append(body)
        return 200, {"message": {"content": "{}"}, "prompt_eval_count": 10, "eval_count": 1, "total_duration": 1_000_000}
    t = OllamaTransport(post=post)
    with pytest.raises(ModelOutputError):                                      # '{}' violates the schema and is still rejected by validation
        LLMProvider(t, "m", FREE).analyze(AnalysisRequest("T", {"E1": "x 5%."}, "p"))
    fmt = seen[0]["format"]
    assert isinstance(fmt, dict) and {"depth", "summary", "claims"} <= set(fmt["required"])
    assert "uncertainty" in json.dumps(fmt)                                    # the field the free-form mode let a model omit
    t.complete(model="m", system="s", user="u", max_tokens=5)
    assert seen[1]["format"] == "json"                                         # no schema given -> plain JSON mode


def test_unsupported_generalizations_and_invented_numbers_never_reach_the_local_model():
    t, _ = fake_ollama()
    calls = []
    real = t._post
    t._post = lambda *a: (calls.append(a), real(*a))[1]
    prov = LLMProvider(t, "qwen2.5:7b", FREE)
    evid = "Accuracy rose from 70% to 80% in the trial. More follow-up is needed."
    for claim, expected in (("Accuracy rose from 70% to 80% in the trial, and this generalizes to all other populations and settings.", "NEEDS_REVIEW"),
                            ("Accuracy rose from 70% to 120% in the trial.", "FAIL")):  # unsupported universal -> review; invented number -> proven defect
        r = B.system_verdict(item(1, claim=claim, quote="Accuracy rose from 70% to 80% in the trial.", evidence=evid), prov)
        assert (r["verdict"], r["by"]) == (expected, "code")
    assert calls == []                                                         # decided by code: zero inference spent
