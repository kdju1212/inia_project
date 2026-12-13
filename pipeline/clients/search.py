"""웹 검색 클라이언트. 웹 검색 도구가 없는 LLM(Groq 등)을 쓸 때 리서치 단계가 먼저 검색해서
결과(제목, URL, 본문 요약)를 프롬프트에 넣어 준다.

실제 구현은 Tavily Search API(`POST https://api.tavily.com/search`)다.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from typing import Any, Protocol

from pipeline.clients._retry import api_retry, check_response

logger = logging.getLogger(__name__)

TAVILY_URL = "https://api.tavily.com/search"
MAX_CONTENT_CHARS = 1200  # 결과 하나당 프롬프트에 넣을 본문 길이 상한


@dataclass
class SearchResult:
    title: str
    url: str
    content: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


class SearchClient(Protocol):
    searches: int  # 지금까지 호출한 검색 횟수 (비용 기록용)

    def search(self, query: str, max_results: int = 5) -> list[SearchResult]: ...


class TavilySearchClient:
    def __init__(self, api_key: str, search_depth: str = "basic", session: Any = None):
        if session is None:
            import requests

            session = requests.Session()
        self._session = session
        self._api_key = api_key
        self.search_depth = search_depth
        self.searches = 0

    @api_retry
    def _post(self, payload: dict) -> dict:
        response = self._session.post(
            TAVILY_URL,
            headers={"Authorization": f"Bearer {self._api_key}"},
            json=payload,
            timeout=60,
        )
        return check_response(response, redact=(self._api_key,)).json()

    def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
        data = self._post({"query": query, "max_results": max_results, "search_depth": self.search_depth})
        self.searches += 1
        results: list[SearchResult] = []
        for item in data.get("results") or []:
            url = str(item.get("url") or "").strip()
            if not url:
                continue
            results.append(
                SearchResult(
                    title=str(item.get("title") or "").strip(),
                    url=url,
                    content=str(item.get("content") or "").strip()[:MAX_CONTENT_CHARS],
                )
            )
        logger.info("검색 %r: 결과 %d개", query, len(results))
        return results


def _selftest() -> str:
    from pipeline.clients.selftest import require_env

    env = require_env("TAVILY_API_KEY")
    results = TavilySearchClient(env["TAVILY_API_KEY"]).search("first day at work tips", max_results=1)
    return f"results={len(results)} first={results[0].url if results else None}"


if __name__ == "__main__":
    from pipeline.clients.selftest import selftest_main

    selftest_main("search", _selftest)
