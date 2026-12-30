"""Free, local-only benchmark tooling. Network: OpenAlex (free) only for `candidates`. Inference: local Ollama only. No paid API is
imported or reachable from here.
  candidates : fetch abstracts, have the local model propose claims, add deterministic hard negatives -> benchmark/candidates.jsonl
               (+ a blank labels template). Origins are written to a SIDE file so the human labeler is not biased by them.
  run        : verify items with the system's own logic on the local model, score against HUMAN labels, write benchmark/REPORT.md."""
import argparse
import hashlib
import json
import sys
import time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.researchmind import benchmark as B  # noqa: E402
from backend.researchmind.adapters.http import AllowlistedHttp  # noqa: E402
from backend.researchmind.adapters.llm import LLMProvider  # noqa: E402
from backend.researchmind.adapters.ollama import OllamaTransport  # noqa: E402
from backend.researchmind.adapters.openalex import OpenAlexSource  # noqa: E402
from backend.researchmind.local import FREE  # noqa: E402
from backend.researchmind.pipeline import GUARD, _block  # noqa: E402
from backend.researchmind.ports import AnalysisRequest  # noqa: E402

DIR = Path(__file__).resolve().parents[1] / "benchmark"


def provider(model: str, num_ctx: int = 8192, max_tokens: int = 1500) -> LLMProvider:
    t = OllamaTransport(num_ctx=num_ctx)
    t.ensure_installed(model)  # lists installed models; never downloads
    return LLMProvider(t, model, FREE, max_tokens=max_tokens, max_input_tokens=num_ctx - max_tokens - 256)


def _save(path: Path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)  # atomic: a stop mid-write never corrupts completed work


def candidates(a):
    """Resumable: fetched abstracts and each paper's analysis are cached on disk, so a restart repeats nothing that already finished."""
    DIR.mkdir(exist_ok=True)
    if (DIR / "labels.jsonl").exists():
        sys.exit("refusing: labels.jsonl exists, so candidates.jsonl is frozen. Start a new benchmark directory to add items.")
    abstracts_p, cache_p = DIR / "abstracts.json", DIR / "analysis_cache.json"
    if abstracts_p.exists():
        found = json.loads(abstracts_p.read_text(encoding="utf-8"))
    else:
        found = [dict(source=c.source, record_id=c.source_record_id, title=c.title, url=str(c.canonical_url), text=c.evidence[0].content)
                 for c in OpenAlexSource(AllowlistedHttp({"api.openalex.org"})).search(a.query, limit=a.n * 4)
                 if c.evidence and 300 <= len(c.evidence[0].content) <= 2500 and (not a.require or a.require.lower() in (c.title + c.evidence[0].content).lower())][:a.n]
        _save(abstracts_p, found)
    cache = json.loads(cache_p.read_text(encoding="utf-8")) if cache_p.exists() else {}
    prov = provider(a.model, max_tokens=900)
    for f in found:
        if f["record_id"] in cache:
            continue
        t0 = time.time()
        try:
            out, _ = prov.analyze(AnalysisRequest(f["title"], {"E1": f["text"]}, GUARD + f"\nExtract exactly {a.claims} claim(s)" + (f", preferring one about: {a.focus}" if a.focus else "") + ".\n" + _block("E1", f["text"])))
        except Exception as e:  # one bad abstract must not lose the rest; it is retried on the next run
            print(f"skip {f['record_id']}: {type(e).__name__}: {str(e)[:100]}", flush=True)
            continue
        cache[f["record_id"]] = out.model_dump(mode="json")
        _save(cache_p, cache)
        print(f"{f['record_id']}: {len(out.claims)} claims in {time.time() - t0:.0f}s", flush=True)
    items, origins = [], {}
    for f in found:
        for cl in (cache.get(f["record_id"], {}).get("claims") or [])[:a.claims]:
            variants = [(cl["statement"], "model")]
            p = B.perturb(cl["statement"]) if a.perturb else None
            if p:
                variants.append((p[0], f"perturbed:{p[1]}"))
            for stmt, origin in variants:
                iid = hashlib.sha256(f"{f['record_id']}|{stmt}".encode()).hexdigest()[:16]
                if iid not in origins:
                    items.append(B.Item(iid, f["source"], f["record_id"], f["title"], f["url"], f["text"], stmt, cl["quote"]))
                    origins[iid] = origin
    items.sort(key=lambda i: i.item_id)  # order carries no information about origin
    (DIR / "candidates.jsonl").write_text("".join(json.dumps(i.__dict__, ensure_ascii=False) + "\n" for i in items), encoding="utf-8")
    _save(DIR / "origins.json", origins)
    (DIR / "labels.template.jsonl").write_text("".join(json.dumps({"item_id": i.item_id, "label": None, "labeler": None, "labeled_at": None, "notes": ""}) + "\n" for i in items), encoding="utf-8")
    print(f"{len(cache)}/{len(found)} papers analysed; {len(items)} candidate items; splits: {dict((s, sum(B.split_for(B.paper_key(i)) == s for i in items)) for s in B.SPLITS)}")


def run(a):
    global DIR
    DIR = Path(__file__).resolve().parents[1] / a.dir
    items = B.load_items(DIR / "candidates.jsonl")
    labels = B.load_labels(DIR / "labels.jsonl", items)
    todo = [i for i in items if i.item_id in labels] if a.only_labeled else items
    cache_path = DIR / f"results_{a.model.replace(':', '_')}.json"
    results = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    prov = provider(a.model)
    for n, it in enumerate(todo[:a.limit] if a.limit else todo, 1):
        if it.item_id not in results or results[it.item_id].get("by") == "error":
            results[it.item_id] = B.system_verdict(it, prov)
            cache_path.write_text(json.dumps(results, indent=1))
            print(f"[{n}/{len(todo)}] {it.item_id} -> {results[it.item_id]['verdict']} ({results[it.item_id]['by']})", flush=True)
    sha = hashlib.sha256((DIR / "candidates.jsonl").read_bytes()).hexdigest()
    (DIR / "REPORT.md").write_text(B.render_report(B.evaluate(items, results, labels, min_n=a.min_n), B.performance(results),
                                                   {"model": a.model, "items_sha256": sha, "min_n": a.min_n}), encoding="utf-8")
    print((DIR / "REPORT.md").read_text())


p = argparse.ArgumentParser()
p.add_argument("--model", default="qwen2.5:7b")
p.add_argument("--dir", default="benchmark", help="benchmark directory under the repo root")
sub = p.add_subparsers(dest="cmd", required=True)
c = sub.add_parser("candidates")
c.add_argument("--query", required=True), c.add_argument("--n", type=int, default=10), c.add_argument("--claims", type=int, default=2)
c.add_argument("--require", help="keep only abstracts/titles containing this word (relevance filter)"), c.add_argument("--focus", help="what the claim should be about")
c.add_argument("--perturb", action="store_true", help="also add deterministic hard-negative variants (no extra generation, but more items to verify)")
r = sub.add_parser("run")
r.add_argument("--only-labeled", action="store_true"), r.add_argument("--limit", type=int), r.add_argument("--min-n", type=int, default=30)
a = p.parse_args()
{"candidates": candidates, "run": run}[a.cmd](a)
