"""Human-labeled verification benchmark: does the system pass only claims that the evidence text actually supports?
Rules (SOP / evaluation skill): labels come from a named human; machine labelers are refused; labelers' disagreements are kept and
excluded from scoring (counted, never resolved by a model); calibration and held-out are a frozen deterministic partition; rates are
reported with denominators and 95% Wilson intervals, or as 'insufficient sample'. No labels -> no scores. Nothing is invented."""
import hashlib
import json
import math
import re
import statistics
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5
from .adapters.llm import LLMProvider
from .contracts import Claim, Evidence, Verdict, check_claim_grounding, content_sha256, split_problems
from .llm_dto import resolve_verification
from .pipeline import GUARD, _block
from .ports import ModelOutputError, ProviderRejected, VerifyRequest

GOLD = ("PASS", "FAIL", "INSUFFICIENT_EVIDENCE")
SYSTEM = GOLD + ("NEEDS_REVIEW",)
SPLITS = ("calibration", "heldout")
NS = uuid5(NAMESPACE_URL, "https://researchmind.local/benchmark")
MACHINE = re.compile(r"llm|gpt|claude|qwen|ollama|llama|mistral|gemini|assistant|fixture|judge|script|\b(ai|bot|auto|model)\b", re.I)  # a guard, not authentication


@dataclass(frozen=True)
class Item:
    item_id: str
    source: str
    record_id: str
    title: str
    url: str
    evidence: str
    claim: str
    quote: str


def paper_key(item: "Item") -> str:
    return f"{item.source}:{item.record_id}"


def split_for(paper: str) -> str:
    """Frozen and grouped BY PAPER: every claim of a paper lands in the same split (no leakage between calibration and held-out),
    and adding papers never moves existing ones."""
    return SPLITS[int(hashlib.sha256(paper.encode()).hexdigest()[:8], 16) % 2]


def load_items(path: Path) -> list[Item]:
    items = [Item(**json.loads(l)) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    if len({i.item_id for i in items}) != len(items):
        raise ValueError("duplicate item_id in the candidate file")
    return items


def load_labels(path: Path, items: list[Item]) -> dict[str, dict]:
    """item_id -> {gold, labelers, disagreement}. Lines with label null are an unfilled template and are ignored."""
    known, seen, out = {i.item_id for i in items}, {}, {}
    if path.exists():
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            r = json.loads(line)
            if r.get("label") is None:
                continue
            who = (r.get("labeler") or "").strip()
            if r["item_id"] not in known or r["label"] not in GOLD:
                raise ValueError(f"labels line {n}: unknown item or label not in {GOLD}")
            if not who or MACHINE.search(who):
                raise ValueError(f"labels line {n}: labeler must be a named human (got {who!r}); machine labels are not ground truth")
            if not r.get("labeled_at"):
                raise ValueError(f"labels line {n}: labeled_at is required")
            if (r["item_id"], who) in seen:
                raise ValueError(f"labels line {n}: {who} labelled {r['item_id']} twice")
            seen[(r["item_id"], who)] = r["label"]
    for (iid, who), label in seen.items():
        e = out.setdefault(iid, {"labels": {}})
        e["labels"][who] = label
    return {iid: {"gold": next(iter(set(e["labels"].values()))) if len(set(e["labels"].values())) == 1 else None,
                  "labelers": sorted(e["labels"]), "disagreement": len(set(e["labels"].values())) > 1} for iid, e in out.items()}


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p, d = k / n, 1 + z * z / n
    c, h = (p + z * z / (2 * n)) / d, z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def _rate(k: int, n: int, min_n: int) -> dict:
    if n < min_n:
        return {"status": "insufficient sample", "k": k, "n": n, "min_n": min_n}
    lo, hi = wilson(k, n)
    return {"status": "ok", "k": k, "n": n, "rate": k / n, "ci95": [lo, hi]}


def evaluate(items: list[Item], results: dict[str, dict], labels: dict[str, dict], *, min_n: int = 30) -> dict:
    """Per split. false_pass_rate = P(system PASS | gold not PASS) is the headline: the system must not let unsupported claims through.
    NEEDS_REVIEW counts as 'not PASS'. Items the system errored on are excluded and counted."""
    report = {}
    for sp in SPLITS:
        ids = [i.item_id for i in items if split_for(paper_key(i)) == sp]
        lab = [i for i in ids if i in labels]
        gold = {i: labels[i]["gold"] for i in lab if not labels[i]["disagreement"]}
        scored = [i for i in gold if results.get(i, {}).get("verdict")]
        conf = Counter((gold[i], results[i]["verdict"]) for i in scored)
        sys_pass = [i for i in scored if results[i]["verdict"] == "PASS"]
        g = lambda i: gold[i]
        report[sp] = {
            "items": len(ids), "labeled": len(lab), "disagreements": sum(labels[i]["disagreement"] for i in lab),
            "system_errors": sum(1 for i in gold if not results.get(i, {}).get("verdict")), "scored": len(scored),
            "confusion": {f"{a}->{b}": c for (a, b), c in sorted(conf.items())},
            "false_pass_rate": _rate(sum(1 for i in sys_pass if g(i) != "PASS"), sum(1 for i in scored if g(i) != "PASS"), min_n),
            "supported_recall": _rate(len(sys_pass) - sum(1 for i in sys_pass if g(i) != "PASS"), sum(1 for i in scored if g(i) == "PASS"), min_n),
            "pass_precision": _rate(len(sys_pass) - sum(1 for i in sys_pass if g(i) != "PASS"), len(sys_pass), min_n)}
    return report


def perturb(statement: str) -> tuple[str, str] | None:
    """Deterministic hard-negative candidates (a human still labels them; a perturbation may turn out supported)."""
    m = re.search(r"(\d+(?:\.\d+)?)(\s?%)", statement)
    if m:
        v = float(m.group(1)) * 1.5
        return statement[:m.start()] + f"{v:.1f}".rstrip("0").rstrip(".") + m.group(2) + statement[m.end():], "number"
    for a, b in (("increased", "decreased"), ("improved", "worsened"), ("higher", "lower"), ("outperformed", "underperformed"), ("reduced", "increased"), ("significant", "non-significant")):
        m = re.search(rf"\b{a}\b", statement, re.I)
        if m:
            return statement[:m.start()] + b + statement[m.end():], "direction"
    return statement.rstrip(". ") + ", and this generalizes to all other populations and settings.", "overgeneralization"


def system_verdict(item: Item, provider: LLMProvider) -> dict:
    """The system's own verdict logic: code grounding check first, the model only for grounded claims (as in the pipeline)."""
    paper, t0 = uuid5(NS, f"paper|{item.source}|{item.record_id}"), time.monotonic()
    ev = Evidence(evidence_id=uuid5(NS, f"ev|{item.item_id}"), paper_id=paper, access_level="E1", source_url=item.url, locator="abstract", content=item.evidence,
                  retrieved_at="2026-01-01T00:00:00Z", content_hash=content_sha256(item.evidence))
    claim = Claim(claim_id=uuid5(NS, f"claim|{item.item_id}"), paper_id=paper, statement=item.claim, claim_kind="author_report", evidence_ids=[ev.evidence_id],
                  context={}, limitations=[], uncertainty="benchmark", quote=item.quote)
    problems = check_claim_grounding(claim, [ev])
    if problems:
        return {"verdict": "FAIL" if split_problems(problems)[0] else "NEEDS_REVIEW", "by": "code", "rationale": "; ".join(problems), "latency_ms": 0, "input_tokens": 0, "output_tokens": 0}
    req = VerifyRequest({"C1": {"statement": item.claim, "quote": item.quote, "evidence": ["E1"]}}, {"E1": item.evidence}, GUARD + "\n" + _block("E1", item.evidence))
    try:
        out, usage = provider.verify(req)
        v = resolve_verification(out, claim_handles={"C1": claim.claim_id}, evidence_handles={"E1": ev.evidence_id}).verifications
        verdict = v[0].verdict.value if v else "NEEDS_REVIEW"
        if verdict == "PASS" and set(v[0].evidence_ids) != {ev.evidence_id}:
            verdict = "NEEDS_REVIEW"
        return {"verdict": verdict, "by": "model", "rationale": v[0].rationale if v else "no verdict returned", "latency_ms": usage.latency_ms,
                "input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens, "wall_ms": int((time.monotonic() - t0) * 1000)}
    except ModelOutputError as e:
        return {"verdict": "NEEDS_REVIEW", "by": "model", "rationale": f"invalid output: {str(e)[:120]}", "latency_ms": e.usage.latency_ms,
                "input_tokens": e.usage.input_tokens, "output_tokens": e.usage.output_tokens}
    except ProviderRejected as e:
        return {"verdict": None, "by": "error", "rationale": str(e)[:200]}  # local failure: counted, never rerouted anywhere


def performance(results: dict[str, dict]) -> dict:
    lat = sorted(r["latency_ms"] for r in results.values() if r.get("by") == "model" and r.get("latency_ms"))
    return {"model_calls": sum(1 for r in results.values() if r.get("by") == "model"), "code_decided": sum(1 for r in results.values() if r.get("by") == "code"),
            "errors": sum(1 for r in results.values() if r.get("by") == "error"),
            "latency_ms_median": statistics.median(lat) if lat else None, "latency_ms_p95": lat[min(len(lat) - 1, math.ceil(0.95 * len(lat)) - 1)] if lat else None,
            "input_tokens": sum(r.get("input_tokens") or 0 for r in results.values()), "output_tokens": sum(r.get("output_tokens") or 0 for r in results.values()),
            "provider_cost_usd": 0, "note": "local compute: provider cost is $0; wall-clock latency is the cost"}


def render_report(rep: dict, perf: dict, meta: dict) -> str:
    def cell(m):
        return f"{m['k']}/{m['n']} = {m['rate']:.1%} (95% CI {m['ci95'][0]:.1%}-{m['ci95'][1]:.1%})" if m["status"] == "ok" else f"UNAVAILABLE: {m['status']} (n={m['n']}, need {m['min_n']})"
    out = [f"# Benchmark report", f"- model: `{meta['model']}` (local, free)  - items file sha256: `{meta['items_sha256'][:16]}`  - min sample per metric: {meta['min_n']}",
           f"- performance: {json.dumps(perf)}", ""]
    for sp, r in rep.items():
        out += [f"## {sp}", f"items {r['items']}, human-labeled {r['labeled']}, labeler disagreements (excluded) {r['disagreements']}, system errors (excluded) {r['system_errors']}, scored {r['scored']}",
                f"- false-pass rate (unsupported claims the system passed): {cell(r['false_pass_rate'])}",
                f"- supported recall: {cell(r['supported_recall'])}", f"- PASS precision: {cell(r['pass_precision'])}", f"- confusion (gold->system): {r['confusion'] or 'none'}", ""]
    if not any(r["labeled"] for r in rep.values()):
        out += ["**No human labels exist yet, so no quality scores are reported.** Label `benchmark/labels.jsonl` (see benchmark/README.md)."]
    out += ["", "No acceptance thresholds have been approved; these numbers are informational until the owner sets them using the calibration split."]
    return "\n".join(out) + "\n"
