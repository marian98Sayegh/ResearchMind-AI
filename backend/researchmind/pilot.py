"""Live-pilot guard and wiring. Hard limits are enforced in code before any source or provider is touched, in addition to the
database budget ceiling. Configuration comes from the environment; nothing here contains a key or a price assumption."""
import math
import os
import re
from .adapters import CompositeSource
from .adapters.arxiv import ArxivSource
from .adapters.http import AllowlistedHttp
from .adapters.llm import LLMProvider, Prices
from .contracts import Plan
from .controller import Controller
from .pipeline import Pipeline

PILOT_MAX_PAPERS = 10
PILOT_SOURCES = frozenset({"openalex", "arxiv"})


class PilotRefused(Exception):
    pass


def assert_pilot_plan(plan: Plan, cap_microusd: int) -> None:
    if not 0 < plan.budget_microusd <= cap_microusd:
        raise PilotRefused(f"plan budget {plan.budget_microusd} is outside the pilot cap {cap_microusd}")
    if plan.max_concurrency != 1:  # one paid call in flight at a time: a failed or unknown-outcome call stops further paid dispatch
        raise PilotRefused("pilot plans must set max_concurrency to 1")
    if plan.target_papers > PILOT_MAX_PAPERS:
        raise PilotRefused(f"pilot is limited to {PILOT_MAX_PAPERS} papers")
    if not set(plan.approved_sources) <= PILOT_SOURCES:
        raise PilotRefused(f"pilot sources are limited to {sorted(PILOT_SOURCES)}")


def per_call_reservation(prices: Prices, max_tokens: int, input_tokens: int = 8000) -> int:
    """Conservative worst case for ONE call: input at the size the provider refuses to exceed, output at the full cap
    (for always-thinking models the cap includes thinking tokens, so this is a true ceiling)."""
    return math.ceil((input_tokens * prices.input_microusd_per_mtok + max_tokens * prices.output_microusd_per_mtok) / 1_000_000)


def estimate_pilot_cost(plan: Plan, prices: Prices, max_tokens: int, input_tokens: int = 8000) -> dict:
    """Upper bound for ONE cycle: analysis + verification for every paper, one synthesis, every task retried to its limit."""
    per_call = per_call_reservation(prices, max_tokens, input_tokens)
    calls = (2 * plan.target_papers + 1) * (1 + plan.max_task_retries)
    worst = per_call * calls
    return dict(per_call_reservation_microusd=per_call, max_calls=calls, worst_case_microusd=worst, plan_budget_microusd=plan.budget_microusd,
                budget_covers_worst_case=plan.budget_microusd >= worst)


def _need(env, key: str) -> str:
    if not env.get(key):
        raise PilotRefused(f"missing configuration: {key}")
    return env[key]


def build_live_pipeline(ctl: Controller, env=os.environ, *, http=None, transport=None, source=None) -> Pipeline:
    """Everything is injectable so tests use mocks. With no injected transport the Anthropic SDK is used (live, billed)."""
    cap = int(_need(env, "RM_PILOT_CAP_MICROUSD"))
    model_id = _need(env, "RM_MODEL_ID")
    prices = Prices(int(_need(env, "RM_PRICE_IN_MICROUSD_PER_MTOK")), int(_need(env, "RM_PRICE_OUT_MICROUSD_PER_MTOK")))
    max_tokens = int(env.get("RM_MAX_OUTPUT_TOKENS", "4000"))
    if not re.fullmatch(r"[A-Za-z0-9._:-]{3,80}", model_id):
        raise PilotRefused("RM_MODEL_ID must be an exact model id (letters, digits, . _ : -), no spaces")
    if min(prices.input_microusd_per_mtok, prices.output_microusd_per_mtok, cap) <= 0 or not 256 <= max_tokens <= 128_000:
        raise PilotRefused("prices and cap must be positive and RM_MAX_OUTPUT_TOKENS within 256..128000")
    per_call = per_call_reservation(prices, max_tokens)
    if per_call > cap:
        raise PilotRefused(f"the cap {cap} cannot cover even one call's reservation ({per_call}); raise the cap or lower RM_MAX_OUTPUT_TOKENS")
    if transport is None:
        from .adapters.anthropic_transport import AnthropicTransport
        transport = AnthropicTransport()
    if source is None:
        from .adapters.openalex import OpenAlexSource
        http = http or AllowlistedHttp({"api.openalex.org", "export.arxiv.org"})
        source = CompositeSource([OpenAlexSource(http, mailto=env.get("RM_MAILTO")), ArxivSource(http)])
    return Pipeline(ctl, source, LLMProvider(transport, model_id, prices, max_tokens=max_tokens),
                    estimates={"analysis": per_call, "verification": per_call, "synthesis": per_call},
                    plan_guard=lambda plan: assert_pilot_plan(plan, cap))
