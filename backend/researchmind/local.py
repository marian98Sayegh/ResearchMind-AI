"""Local-only, free-only pipeline wiring. Guarantees, in code: free literature sources only (OpenAlex, arXiv), loopback Ollama only,
and a plan budget of 0, so even a bug that tried a paid call would fail its reservation in the database. No paid transport is imported."""
import os
from .adapters import CompositeSource
from .adapters.arxiv import ArxivSource
from .adapters.http import AllowlistedHttp
from .adapters.llm import LLMProvider, Prices
from .adapters.ollama import OllamaTransport
from .contracts import Plan
from .controller import Controller
from .pipeline import Pipeline

FREE_SOURCES = frozenset({"openalex", "arxiv"})
FREE = Prices(0, 0)  # local compute is genuinely $0 provider cost (wall-clock is recorded separately as latency)


class LocalRefused(Exception):
    pass


def assert_local_plan(plan: Plan) -> None:
    if plan.budget_microusd != 0:
        raise LocalRefused("local runs must use a plan with budget 0 (no paid usage is approved)")
    if not set(plan.approved_sources) <= FREE_SOURCES:
        raise LocalRefused(f"free sources only: {sorted(FREE_SOURCES)}")


def build_local_pipeline(ctl: Controller, env=os.environ, *, transport: OllamaTransport | None = None, http=None, source=None) -> Pipeline:
    model_id = env.get("RM_LOCAL_MODEL", "qwen2.5:7b")
    num_ctx, max_tokens = int(env.get("RM_LOCAL_NUM_CTX", "8192")), int(env.get("RM_LOCAL_MAX_OUTPUT_TOKENS", "1500"))
    transport = transport or OllamaTransport(env.get("RM_OLLAMA_URL", "http://127.0.0.1:11434"), num_ctx=num_ctx)
    transport.ensure_installed(model_id)  # lists installed models; never downloads
    if source is None:
        from .adapters.openalex import OpenAlexSource
        http = http or AllowlistedHttp({"api.openalex.org", "export.arxiv.org"})
        source = CompositeSource([OpenAlexSource(http, mailto=env.get("RM_MAILTO")), ArxivSource(http)])
    provider = LLMProvider(transport, model_id, FREE, max_tokens=max_tokens, max_input_tokens=num_ctx - max_tokens - 256)
    return Pipeline(ctl, source, provider, estimates={"analysis": 0, "verification": 0, "synthesis": 0}, plan_guard=assert_local_plan, eval_mode="live")
