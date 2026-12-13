from __future__ import annotations

import logging

from pipeline.clients.search import SearchResult

logger = logging.getLogger(__name__)


class MockSearchClient:
    """고정된 가짜 검색 결과를 돌려준다. URL은 example.com이라 실제 출처가 아니다."""

    def __init__(self) -> None:
        self.searches = 0
        self.queries: list[str] = []

    def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
        self.searches += 1
        self.queries.append(query)
        n = len(self.queries)
        logger.info("[mock search] %s", query)
        return [
            SearchResult(
                title=f"Mock result {n}-{i}",
                url=f"https://source{i}.example.com/mock/{n}",
                content=f"Mock content for '{query}' (result {i}).",
            )
            for i in range(1, min(max_results, 2) + 1)
        ]
