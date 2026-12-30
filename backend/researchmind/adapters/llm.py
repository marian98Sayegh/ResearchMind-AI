"""Model provider over an injected transport. TRUSTED usage: token counts come from the transport's response metadata and the
cost from a price table that application config supplies; nothing the model writes can set them (the output DTOs forbid extra
fields, so a model-written 'usage' key is rejected). Unknown price or token count -> cost None (uncertain), never zero."""
import json
import math
from dataclasses import dataclass
from ..contracts import Usage
from ..llm_dto import AnalysisOut, SynthesisOut, VerificationOut
from ..ports import AnalysisRequest, ModelOutputError, ModelTransport, ProviderRejected, SynthesisRequest, TransportReply, VerifyRequest

JSON_RULES = "Reply with ONE JSON object only, matching this JSON Schema exactly (no extra keys, no prose, no code fences):\n"
ROLES = {
    "analyze": ("You extract verifiable claims from paper abstracts. Each claim needs a verbatim quote from the cited evidence handle(s). "
                "Set claim_type for every claim: 'empirical_finding' = a result the authors report from THEIR OWN experiments or analysis in this paper; "
                "'background' = motivation, prior work or a general statement about the field (including the problem the paper addresses); "
                "'method_contribution' = what the authors propose or build, OR how a review was done (number of studies reviewed, search or inclusion method, "
                "taxonomy): a survey's description of its own corpus or method is never an empirical_finding. A broad conclusion about the whole field is "
                "'background' unless the text gives a measurement for it. When unsure whether something is a result, choose 'background'. "
                "For each empirical_finding fill context with the setting the TEXT states for that result, using the keys dataset, models, baselines, metric, "
                "runs, setting (any that apply), each value copied or closely quoted from the text. If the text does not state a key, leave that key out; "
                "if it states none, use {}. Never infer, guess or complete a setting from general knowledge."),
    "verify": "You judge whether each claim is supported by its cited evidence. Judge only what the evidence text states.",
    "synthesize": "You write findings from already-verified claims. Cite only the claim handles you are given; add nothing else.",
}


@dataclass(frozen=True)
class Prices:
    """Integer micro-USD per million tokens, configured by the operator (never guessed by code)."""
    input_microusd_per_mtok: int
    output_microusd_per_mtok: int


def cost_microusd(prices: Prices | None, input_tokens: int | None, output_tokens: int | None) -> int | None:
    if prices is None or input_tokens is None or output_tokens is None:
        return None
    return math.ceil((input_tokens * prices.input_microusd_per_mtok + output_tokens * prices.output_microusd_per_mtok) / 1_000_000)


def _json_object(text: str) -> str:
    a, b = text.find("{"), text.rfind("}")
    if a < 0 or b < a:
        raise ValueError("no JSON object in the reply")
    return text[a:b + 1]


class LLMProvider:
    def __init__(self, transport: ModelTransport, model_id: str, prices: Prices | None, *, max_tokens: int = 4000, max_input_tokens: int = 8000):
        self.transport, self.model_id, self.prices, self.max_tokens = transport, model_id, prices, max_tokens
        self.max_input_tokens = max_input_tokens  # the input size the cost reservation was sized for

    def _call(self, op: str, dto, user: str):
        system = ROLES[op] + "\n" + JSON_RULES + json.dumps(dto.model_json_schema())
        if math.ceil((len(system) + len(user)) / 3) > self.max_input_tokens:  # chars/3 over-counts tokens: err on the side of refusing
            raise ProviderRejected(f"{op}: input would exceed the {self.max_input_tokens}-token budget the reservation covers; not sent")
        reply: TransportReply = self.transport.complete(model=self.model_id, system=system, user=user, max_tokens=self.max_tokens, schema=dto.model_json_schema())
        usage = Usage(model_id=self.model_id, input_tokens=reply.input_tokens, output_tokens=reply.output_tokens, latency_ms=reply.latency_ms,
                      actual_microusd=cost_microusd(self.prices, reply.input_tokens, reply.output_tokens))
        try:
            return dto.model_validate_json(_json_object(reply.text)), usage
        except ValueError as e:  # includes pydantic ValidationError and bad JSON
            raise ModelOutputError(usage, f"{op}: model output rejected (stop_reason={reply.stop_reason}): {str(e)[:200]}") from None

    def analyze(self, req: AnalysisRequest):
        return self._call("analyze", AnalysisOut, f"Paper title: {req.title}\n{req.prompt}")

    def verify(self, req: VerifyRequest):
        claims = "\n".join(f'{h}: statement="{c["statement"]}" quote="{c["quote"]}" evidence={c["evidence"]}' for h, c in req.claims.items())
        return self._call("verify", VerificationOut, f"{req.prompt}\nClaims to judge:\n{claims}")

    def synthesize(self, req: SynthesisRequest):
        claims = "\n".join(f"{h}: {t}" for h, t in req.claims.items())
        return self._call("synthesize", SynthesisOut, f"{req.prompt}\nVerified claims:\n{claims}")
