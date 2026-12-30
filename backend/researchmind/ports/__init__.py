"""Ports: the only seams to the outside world. Roles and the pipeline depend on these protocols, never on a vendor."""
from dataclasses import dataclass
from typing import Protocol
from ..contracts import Candidate, Usage
from ..llm_dto import AnalysisOut, SynthesisOut, VerificationOut


class ProviderTimeout(Exception):
    """The provider call's outcome is unknown (it may have been billed). Never treated as cost zero."""


class ProviderRejected(Exception):
    """The provider refused the request before processing it (auth, validation, rate limit): known NOT billed."""


class SourceError(Exception):
    """A literature source failed or returned something unusable. Sources are free, so this carries no cost."""


class ModelOutputError(ValueError):
    """The provider answered (and was billed) but the output did not fit the schema. `usage` is the measured cost."""

    def __init__(self, usage: Usage, message: str):
        self.usage = usage
        super().__init__(message)


@dataclass(frozen=True)
class HttpResponse:
    status: int
    text: str


class HttpClient(Protocol):
    def get(self, url: str, *, params: dict, headers: dict | None = None) -> HttpResponse: ...


@dataclass(frozen=True)
class TransportReply:
    """What the provider transport measured. Token counts come from provider response metadata, never from model text."""
    text: str
    input_tokens: int | None
    output_tokens: int | None
    latency_ms: int | None
    stop_reason: str | None = None  # provider's own reason (end_turn, max_tokens, refusal, ...), for diagnostics only


class ModelTransport(Protocol):
    def complete(self, *, model: str, system: str, user: str, max_tokens: int, schema: dict | None = None) -> TransportReply: ...


@dataclass(frozen=True)
class AnalysisRequest:
    title: str
    evidence: dict[str, str]  # handle -> evidence text (untrusted data)
    prompt: str


@dataclass(frozen=True)
class VerifyRequest:
    claims: dict[str, dict]  # handle -> {"statement", "quote", "evidence": [handles]}
    evidence: dict[str, str]
    prompt: str


@dataclass(frozen=True)
class SynthesisRequest:
    claims: dict[str, str]  # handle -> verified claim statement (PASS only)
    prompt: str


class SourceAdapter(Protocol):
    def search(self, query: str, *, limit: int) -> list[Candidate]: ...


class ModelProvider(Protocol):
    model_id: str

    def analyze(self, req: AnalysisRequest) -> tuple[AnalysisOut, Usage]: ...
    def verify(self, req: VerifyRequest) -> tuple[VerificationOut, Usage]: ...
    def synthesize(self, req: SynthesisRequest) -> tuple[SynthesisOut, Usage]: ...
