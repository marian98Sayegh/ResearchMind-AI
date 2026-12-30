"""OpenAlex works search -> Candidates (abstracts only: E1, or E0 when no abstract is available)."""
import json
from datetime import datetime, timezone
from uuid import NAMESPACE_URL, uuid5
from ..contracts import Candidate, Evidence, content_sha256
from ..ports import HttpClient, SourceError

NS = uuid5(NAMESPACE_URL, "https://researchmind.local/openalex")
URL = "https://api.openalex.org/works"
SELECT = "id,doi,title,publication_year,type,authorships,abstract_inverted_index,primary_location"


def abstract_text(inv: dict | None) -> str | None:
    if not inv:
        return None
    words = sorted((pos, w) for w, positions in inv.items() for pos in positions)
    return " ".join(w for _, w in words).strip() or None


def _ptype(w: dict) -> str:
    if w.get("type") == "preprint":
        return "preprint"
    src = ((w.get("primary_location") or {}).get("source") or {})
    if w.get("type") == "article":
        return "peer_reviewed" if src.get("type") == "journal" else "other"
    return "unknown" if not w.get("type") else "other"


class OpenAlexSource:
    def __init__(self, http: HttpClient, *, mailto: str | None = None, clock=lambda: datetime.now(timezone.utc)):
        self.http, self.mailto, self.clock = http, mailto, clock

    def search(self, query: str, *, limit: int) -> list[Candidate]:
        params = {"search": query, "per-page": limit, "select": SELECT} | ({"mailto": self.mailto} if self.mailto else {})
        resp = self.http.get(URL, params=params)
        if resp.status != 200:
            raise SourceError(f"openalex returned HTTP {resp.status}")
        try:
            works = json.loads(resp.text)["results"]
        except (ValueError, KeyError, TypeError) as e:
            raise SourceError("openalex response is not the expected JSON") from e
        out = []
        for w in works[:limit]:
            c = self._candidate(w, query)
            if c is not None:
                out.append(c)
        return out

    def _candidate(self, w: dict, query: str) -> Candidate | None:
        oid, title = w.get("id"), (w.get("title") or "").strip()
        if not oid or not title:
            return None  # malformed record: skipped, not guessed
        record = oid.rsplit("/", 1)[-1]
        paper = uuid5(NS, f"paper|{record}")
        url = ((w.get("primary_location") or {}).get("landing_page_url")) or w.get("doi") or oid
        text = abstract_text(w.get("abstract_inverted_index"))
        ev = [Evidence(evidence_id=uuid5(NS, f"ev|{record}|{content_sha256(text)}"), paper_id=paper, access_level="E1", source_url=url,
                       locator="abstract", content=text, retrieved_at=self.clock(), content_hash=content_sha256(text))] if text else []
        try:
            return Candidate(paper_id=paper, title=title, source="openalex", source_record_id=record, doi=w.get("doi"),
                             authors=[a["author"]["display_name"] for a in w.get("authorships", []) if (a.get("author") or {}).get("display_name")],
                             publication_year=w.get("publication_year"), publication_type=_ptype(w), canonical_url=url,
                             access_level="E1" if ev else "E0", evidence=ev, relevance_reason=f"OpenAlex search match for: {query}"[:500])
        except ValueError:
            return None
