from ..contracts import Candidate
from ..ports import SourceAdapter


class CompositeSource:
    """Searches several sources and concatenates results; duplicates across sources are resolved by identifier in the database.
    Any failing source fails the search (SourceError propagates): coverage is never silently reduced."""

    def __init__(self, sources: list[SourceAdapter]):
        self.sources = sources

    def search(self, query: str, *, limit: int) -> list[Candidate]:
        per = max(1, -(-limit // len(self.sources)))
        return [c for s in self.sources for c in s.search(query, limit=per)]
