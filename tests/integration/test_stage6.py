"""Stage 6: pilot readiness, offline. The REAL Anthropic SDK runs against an httpx mock transport (no network, fake key), so request
shape, usage metadata, exception classes and failure classification are verified without any live or billed call."""
import json
import httpx2 as httpx  # the SDK 2.x HTTP layer
import pytest
from backend.researchmind.adapters.anthropic_transport import AnthropicTransport
from backend.researchmind.adapters.llm import LLMProvider, Prices, cost_microusd
from backend.researchmind.contracts import Plan
from backend.researchmind.pilot import PilotRefused, build_live_pipeline, estimate_pilot_cost, per_call_reservation
from backend.researchmind.ports import AnalysisRequest, ModelOutputError, ProviderRejected, ProviderTimeout, TransportReply
from .test_controller import OWNER, PLAN, ctl, dsn, q  # noqa: F401
from .test_pipeline import budget, n
from .test_stage5 import ENV, MockHttp, MockTransport

anthropic = pytest.importorskip("anthropic")
pytestmark = pytest.mark.db
PRICES = Prices(2_000_000, 10_000_000)
REQ = AnalysisRequest("T", {"E1": "Rose by 5%."}, "p")
GOOD = {"depth": "L1", "summary": "s", "claims": []}


def message(text, stop="end_turn", inp=1000, out=200, content=None):
    return {"id": "msg_x", "type": "message", "role": "assistant", "model": "mock-model", "stop_reason": stop, "stop_sequence": None,
            "content": content if content is not None else [{"type": "text", "text": text}], "usage": {"input_tokens": inp, "output_tokens": out}}


def sdk(handler, **kw) -> AnthropicTransport:
    """The production constructor path (max_retries=0 by default), pointed at a mock transport instead of the network."""
    return AnthropicTransport(api_key="test-key-not-real", http_client=httpx.Client(transport=httpx.MockTransport(handler)), **kw)


def respond(status=200, body=None):
    def handler(request):
        return httpx.Response(status, json=body if body is not None else {"type": "error", "error": {"type": "api_error", "message": "x"}})
    return handler


# ================================================================ SDK compatibility
def test_request_shape_and_usage_metadata_match_the_sdk():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=message(json.dumps(GOOD)))
    reply = sdk(handler).complete(model="mock-model", system="SYS", user="USER", max_tokens=1234)
    (r,) = seen
    body = json.loads(r.content)
    assert (r.method, r.url.path, r.headers["authorization"]) == ("POST", "/v1/messages", "Bearer test-key-not-real") and "anthropic-version" in r.headers
    assert body == {"model": "mock-model", "max_tokens": 1234, "system": "SYS", "messages": [{"role": "user", "content": "USER"}]}  # no sampling params, no thinking override
    assert reply == TransportReply(json.dumps(GOOD), 1000, 200, reply.latency_ms, "end_turn")
    out, usage = LLMProvider(sdk(lambda r: httpx.Response(200, json=message(json.dumps(GOOD)))), "mock-model", PRICES).analyze(REQ)
    assert (out.depth, usage.actual_microusd, usage.input_tokens, usage.output_tokens) == ("L1", 4000, 1000, 200)


@pytest.mark.parametrize("status", [400, 401, 403, 404, 413, 422, 429])
def test_refused_before_processing_is_known_not_billed(status):
    calls = []
    with pytest.raises(ProviderRejected):
        sdk(lambda r: (calls.append(1), respond(status)(r))[1]).complete(model="m", system="s", user="u", max_tokens=10)
    assert len(calls) == 1                                                     # the SDK did not retry behind our back


@pytest.mark.parametrize("status", [408, 409, 500, 502, 503, 529])
def test_server_side_failures_are_outcome_unknown(status):
    calls = []
    with pytest.raises(ProviderTimeout):
        sdk(lambda r: (calls.append(1), respond(status)(r))[1]).complete(model="m", system="s", user="u", max_tokens=10)
    assert len(calls) == 1


@pytest.mark.parametrize("exc", [httpx.ConnectError("down"), httpx.ReadTimeout("slow")])
def test_network_failures_are_outcome_unknown(exc):
    def handler(request):
        raise exc
    with pytest.raises(ProviderTimeout):
        sdk(handler).complete(model="m", system="s", user="u", max_tokens=10)


def test_truncated_and_refused_outputs_are_billed_but_rejected():
    prov = lambda body: LLMProvider(sdk(lambda r: httpx.Response(200, json=body)), "mock-model", PRICES)
    with pytest.raises(ModelOutputError, match="max_tokens") as e:
        prov(message('{"depth": "L1", "summ', stop="max_tokens", out=4000)).analyze(REQ)
    assert e.value.usage.actual_microusd == 1000 * 2 + 4000 * 10              # the cost of the cut-off answer is still charged
    with pytest.raises(ModelOutputError, match="refusal") as e:
        prov(message("", stop="refusal", content=[], out=0)).analyze(REQ)
    assert e.value.usage.actual_microusd == 2000


# ================================================================ token limits and conservative reservations
def test_oversized_input_is_refused_locally_without_a_call():
    class Spy(MockTransport):
        pass
    t = Spy()
    big = AnalysisRequest("T", {"E1": "x"}, "x" * 30_000)                      # ~7.5k+ tokens of prompt on top of schema/system text
    with pytest.raises(ProviderRejected, match="token budget"):
        LLMProvider(t, "m", PRICES, max_input_tokens=8000).analyze(big)
    assert t.calls == []


def test_reservation_is_a_true_ceiling_and_the_worst_case_cost_is_bounded():
    per_call = per_call_reservation(PRICES, 4000)
    assert per_call == 56_000 and cost_microusd(PRICES, 8000, 4000) == per_call  # max input x max output == the reservation
    plan = Plan(**(PLAN | {"approved_sources": ["openalex", "arxiv"], "target_papers": 10, "budget_microusd": 500_000}))
    est = estimate_pilot_cost(plan, PRICES, 4000)
    assert (est["max_calls"], est["worst_case_microusd"], est["budget_covers_worst_case"]) == (63, 63 * 56_000, False)
    assert estimate_pilot_cost(plan.model_copy(update={"budget_microusd": 4_000_000}), PRICES, 4000)["budget_covers_worst_case"] is True


@pytest.mark.parametrize("change,why", [({"RM_MODEL_ID": "claude sonnet"}, "exact model id"), ({"RM_MODEL_ID": ""}, "RM_MODEL_ID"),
                                        ({"RM_PRICE_IN_MICROUSD_PER_MTOK": "0"}, "positive"), ({"RM_MAX_OUTPUT_TOKENS": "100"}, "256"),
                                        ({"RM_MAX_OUTPUT_TOKENS": "bad"}, "invalid literal"), ({"RM_PILOT_CAP_MICROUSD": "1000"}, "cannot cover even one call")])
def test_model_configuration_is_validated_before_anything_is_built(change, why):
    with pytest.raises((PilotRefused, ValueError), match=why):
        build_live_pipeline(None, ENV | change, transport=MockTransport(), source=object())


# ================================================================ failure handling through the whole pipeline (mocks)
def live_project(ctl, **kw):
    plan = Plan(**(PLAN | {"approved_sources": ["openalex", "arxiv"], "target_papers": 5, "daily_cap": 5, "budget_microusd": 500_000, "max_concurrency": 1} | kw))
    pid = ctl.create_project(OWNER, "pilot", plan)
    ctl.approve_plan(OWNER, pid, 1, approve=True)
    return pid


def test_provider_refusals_cost_nothing_and_never_block_the_budget(ctl, dsn):
    class Refusing(MockTransport):
        def complete(self, **kw):
            self.calls.append(1)
            raise ProviderRejected("HTTP 401")
    pid, tr = live_project(ctl), Refusing()
    res = build_live_pipeline(ctl, ENV, http=MockHttp(), transport=tr).run_cycle(OWNER, pid, "k1", worker_id="w")
    assert res.final_status == "partial" and res.report_id is None and len(tr.calls) == 2 * 3   # 2 papers x (1 try + 2 retries), then failed
    b = budget(dsn, pid)
    assert (b["reserved_microusd"], b["confirmed_spend_microusd"], b["reconciliation_required"]) == (0, 0, False)


def test_server_error_leaves_an_unresolved_charge_and_stops_paid_dispatch(ctl, dsn):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(500, json={"type": "error", "error": {"type": "api_error", "message": "boom"}})
    pid = live_project(ctl)
    res = build_live_pipeline(ctl, ENV, http=MockHttp(), transport=sdk(handler)).run_cycle(OWNER, pid, "k1", worker_id="w")
    assert (res.final_status, res.blocked_reason, len(calls)) == ("blocked", "reconciliation", 1)   # one attempt, no SDK retry, nothing further paid
    b = budget(dsn, pid)
    assert b["reconciliation_required"] is True and b["reserved_microusd"] > 0 and b["confirmed_spend_microusd"] == 0
    for u in q(dsn, "SELECT usage_id FROM usage_events WHERE project_id = %s AND state = 'uncertain'", (pid,)):
        ctl.reconcile_usage(OWNER, pid, u["usage_id"], no_charge=True)         # the owner confirms with the provider that nothing was billed
    assert budget(dsn, pid)["reconciliation_required"] is False


def test_source_outage_is_free_and_ends_the_cycle_without_provider_calls(ctl, dsn):
    pid, tr = live_project(ctl), MockTransport()
    res = build_live_pipeline(ctl, ENV, http=MockHttp(status=503), transport=tr).run_cycle(OWNER, pid, "k1", worker_id="w")
    assert res.final_status == "partial" and tr.calls == [] and n(dsn, "papers", pid) == 0
    assert budget(dsn, pid)["confirmed_spend_microusd"] == 0
