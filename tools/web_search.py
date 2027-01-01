"""Tool 2: web search with checked links.

A link reaches the user only if a search engine returned it and the page opened just
now. The language model never writes a URL: it picks results by number.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx
from bs4 import BeautifulSoup
from bs4.builder import ParserRejectedMarkup

USER_AGENT = "Mozilla/5.0 (compatible; TeachingAssistantBot/1.0)"
SKIPPED_SITES = ("pinterest.", "facebook.", "instagram.", "tiktok.", "quora.", "x.com", "twitter.", "linkedin.")
MAX_BYTES = 600_000


class SearchError(Exception):
    """No search engine answered; the message is safe to show to the user."""


@dataclass
class Resource:
    title: str
    url: str
    snippet: str
    excerpt: str = ""  # text read from the page itself


async def find_resources(queries: list[str], per_query: int = 6, limit: int = 10) -> list[Resource]:
    """Search every query, drop repeats, and keep only pages that open."""
    lists = await asyncio.gather(*(_search_web(q, per_query) for q in queries))
    if not any(lists):  # papers fit fewer lectures than web pages, so arXiv is only the fallback
        lists = await asyncio.gather(*(_search_arxiv(q, per_query) for q in queries))
    if not any(lists):
        raise SearchError("Web search did not answer or found nothing. You can try /research again later.")

    # Take the first result of each query, then the second of each, and so on.
    merged: dict[str, Resource] = {}
    for rank in range(per_query):
        for results in lists:
            if rank < len(results):
                merged.setdefault(_canonical(results[rank].url), results[rank])

    async with httpx.AsyncClient(
        timeout=12, follow_redirects=True, headers={"User-Agent": USER_AGENT}
    ) as client:
        checked = await asyncio.gather(*(_open_page(client, r) for r in list(merged.values())[: limit * 2]))
    working = [r for r in checked if r is not None]
    if not working:
        raise SearchError("Web search returned links, but none of the pages opened.")
    return working[:limit]


async def _search_web(query: str, limit: int) -> list[Resource]:
    for wait in (0, 2):  # a second try, because search engines sometimes refuse quick requests
        await asyncio.sleep(wait)
        try:
            results = await asyncio.wait_for(asyncio.to_thread(_duckduckgo, query, limit), timeout=25)
        except Exception:  # the ddgs package raises many types
            continue
        if results:
            return results
    return []


async def _search_arxiv(query: str, limit: int) -> list[Resource]:
    try:
        return await _arxiv(query, limit)
    except (httpx.HTTPError, AttributeError):  # offline, or an answer in another format
        return []


def _duckduckgo(query: str, limit: int) -> list[Resource]:
    from ddgs import DDGS

    rows = DDGS(timeout=12).text(query, max_results=limit + 4)
    results = [Resource(r["title"], r["href"], r.get("body", "")) for r in rows if _allowed(r.get("href", ""))]
    return results[:limit]


async def _arxiv(query: str, limit: int) -> list[Resource]:
    words = [w for w in re.findall(r"\w+", query) if len(w) > 3][:5]
    params = {"search_query": " AND ".join(f"all:{w}" for w in words), "max_results": limit, "sortBy": "relevance"}
    async with httpx.AsyncClient(timeout=15, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as client:
        reply = await client.get("https://export.arxiv.org/api/query", params=params)
        reply.raise_for_status()
    results = []
    for entry in BeautifulSoup(reply.text, "xml").find_all("entry"):
        title, link, summary = (" ".join(entry.find(t).get_text().split()) for t in ("title", "id", "summary"))
        results.append(Resource(f"{title} (arXiv)", link.replace("http://", "https://"), summary[:300]))
    return results


async def _open_page(client: httpx.AsyncClient, item: Resource) -> Resource | None:
    try:
        async with client.stream("GET", item.url) as reply:
            kind = reply.headers.get("content-type", "")
            if reply.status_code != 200 or not ("html" in kind or "pdf" in kind):
                return None
            if "pdf" in kind:
                item.excerpt = item.snippet
                return item
            body = b""
            async for part in reply.aiter_bytes():
                body += part
                if len(body) > MAX_BYTES:
                    break
    except (httpx.HTTPError, httpx.InvalidURL, UnicodeError):
        return None

    try:
        soup = BeautifulSoup(body, "html.parser")
    except ParserRejectedMarkup:  # a damaged page
        return None
    for tag in soup(["script", "style", "nav", "header", "footer", "aside", "form"]):
        tag.decompose()
    paragraphs = [re.sub(r"\s+", " ", p.get_text(" ")).strip() for p in soup.find_all("p")]
    text = " ".join(p for p in paragraphs if len(p) > 60)  # short ones are menus and buttons
    if len(text) < 200:  # empty shells, "enable JavaScript" pages, login walls
        return None
    item.excerpt = text[:900]
    return item


def _allowed(url: str) -> bool:
    parts = urlsplit(url)
    host = parts.netloc.lower().removeprefix("www.")
    return parts.scheme in {"http", "https"} and not any(
        host.startswith(s) or f".{s}" in host for s in SKIPPED_SITES
    )


def _canonical(url: str) -> str:
    parts = urlsplit(url)
    return parts.netloc.lower().removeprefix("www.") + parts.path.rstrip("/")
