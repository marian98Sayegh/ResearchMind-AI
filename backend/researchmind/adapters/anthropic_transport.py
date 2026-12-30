"""Live transport via the official Anthropic SDK (optional dependency: requirements-live.txt). Tests drive it ONLY through an
httpx mock transport; it has never contacted the API. Credentials are resolved by the SDK (env / `ant auth login`), never stored
here. SDK retries are disabled: the controller owns retries and budget, and a hidden retry could bill twice.

Failure classification decides whether a charge is possible, so it is deliberately conservative:
  * 4xx other than 408/409 -> the request was refused before processing: ProviderRejected (known NOT billed)
  * 408/409, 5xx (incl. 529 overloaded), timeouts, connection errors -> ProviderTimeout (outcome unknown: may be billed)"""
import time
from ..ports import ProviderRejected, ProviderTimeout, TransportReply


class AnthropicTransport:
    def __init__(self, *, timeout: float = 120.0, client=None, **client_kwargs):
        import anthropic  # deferred: tests and offline runs never need the SDK
        self._sdk = anthropic
        self.client = client or anthropic.Anthropic(max_retries=0, timeout=timeout, **client_kwargs)

    def complete(self, *, model: str, system: str, user: str, max_tokens: int, schema: dict | None = None) -> TransportReply:
        # `schema` is accepted for interface parity; this transport relies on the prompt-embedded schema and output validation.
        a, t0 = self._sdk, time.monotonic()
        try:
            msg = self.client.messages.create(model=model, max_tokens=max_tokens, system=system, messages=[{"role": "user", "content": user}])
        except a.APIStatusError as e:
            if 400 <= e.status_code < 500 and e.status_code not in (408, 409):
                raise ProviderRejected(f"HTTP {e.status_code}") from e
            raise ProviderTimeout(f"HTTP {e.status_code}") from e
        except (a.APITimeoutError, a.APIConnectionError) as e:
            raise ProviderTimeout(type(e).__name__) from e
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        return TransportReply(text, msg.usage.input_tokens, msg.usage.output_tokens, int((time.monotonic() - t0) * 1000), msg.stop_reason)
