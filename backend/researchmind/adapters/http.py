"""The only network code for literature sources: HTTPS GET to an allowlisted host, no redirects, bounded size and time.
Not exercised by tests (they inject a mock HttpClient); the checks that run before any I/O are tested."""
import urllib.error
import urllib.parse
import urllib.request
from ..ports import HttpResponse, SourceError


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        raise SourceError("redirects are not followed")


class AllowlistedHttp:
    def __init__(self, allowed_hosts: set[str], *, timeout: float = 20.0, max_bytes: int = 2_000_000, user_agent: str = "ResearchMind-pilot"):
        self.allowed, self.timeout, self.max_bytes, self.ua = set(allowed_hosts), timeout, max_bytes, user_agent

    def get(self, url: str, *, params: dict, headers: dict | None = None) -> HttpResponse:
        u = urllib.parse.urlsplit(url)
        if u.scheme != "https" or u.hostname not in self.allowed:
            raise SourceError(f"refused: {u.scheme}://{u.hostname} is not an allowlisted https host")
        full = url + "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(full, headers={"User-Agent": self.ua, **(headers or {})})
        try:
            with urllib.request.build_opener(_NoRedirect).open(req, timeout=self.timeout) as r:
                body = r.read(self.max_bytes + 1)
                status = r.status
        except urllib.error.HTTPError as e:
            return HttpResponse(e.code, "")
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise SourceError(f"source unreachable: {type(e).__name__}") from e
        if len(body) > self.max_bytes:
            raise SourceError("response too large")
        return HttpResponse(status, body.decode("utf-8", errors="replace"))
