"""arXiv Atom API -> Candidates (preprints; abstracts only). The XML parser is the stdlib one, so DTD/entity declarations are
refused outright (entity-expansion attacks) and the response size is already capped by the HTTP layer."""
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from uuid import NAMESPACE_URL, uuid5
from ..contracts import Candidate, Evidence, content_sha256
from ..ports import HttpClient, SourceError

NS = uuid5(NAMESPACE_URL, "https://researchmind.local/arxiv")
URL = "https://export.arxiv.org/api/query"
ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV = "{http://arxiv.org/schemas/atom}"


def _clean(s: str | None) -> str:
    return " ".join((s or "").split())


class ArxivSource:
    def __init__(self, http: HttpClient, *, clock=lambda: datetime.now(timezone.utc)):
        self.http, self.clock = http, clock

    def search(self, query: str, *, limit: int) -> list[Candidate]:
        resp = self.http.get(URL, params={"search_query": f"all:{query}", "start": 0, "max_results": limit})
        if resp.status != 200:
            raise SourceError(f"arxiv returned HTTP {resp.status}")
        if re.search(r"<!(DOCTYPE|ENTITY)", resp.text, re.I):
            raise SourceError("arxiv response contains a DTD/entity declaration; refused")
        try:
            root = ET.fromstring(resp.text)
        except ET.ParseError as e:
            raise SourceError("arxiv response is not valid XML") from e
        out = []
        for e in root.findall(f"{ATOM}entry")[:limit]:
            c = self._candidate(e, query)
            if c is not None:
                out.append(c)
        return out

    def _candidate(self, e, query: str) -> Candidate | None:
        url, title, summary = _clean(e.findtext(f"{ATOM}id")), _clean(e.findtext(f"{ATOM}title")), _clean(e.findtext(f"{ATOM}summary"))
        if not url or not title:
            return None
        record = re.sub(r"v\d+$", "", url.rsplit("/abs/", 1)[-1])
        paper = uuid5(NS, f"paper|{record}")
        year = (e.findtext(f"{ATOM}published") or "")[:4]
        ev = [Evidence(evidence_id=uuid5(NS, f"ev|{record}|{content_sha256(summary)}"), paper_id=paper, access_level="E1", source_url=url,
                       locator="abstract", content=summary, retrieved_at=self.clock(), content_hash=content_sha256(summary))] if summary else []
        try:
            return Candidate(paper_id=paper, title=title, source="arxiv", source_record_id=record, doi=_clean(e.findtext(f"{ARXIV}doi")) or None,
                             authors=[_clean(a.findtext(f"{ATOM}name")) for a in e.findall(f"{ATOM}author") if _clean(a.findtext(f"{ATOM}name"))],
                             publication_year=int(year) if year.isdigit() else None, publication_type="preprint", canonical_url=url,
                             access_level="E1" if ev else "E0", evidence=ev, relevance_reason=f"arXiv search match for: {query}"[:500])
        except ValueError:
            return None
