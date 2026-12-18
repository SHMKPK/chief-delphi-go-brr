"""Small, polite client for the Chief Delphi (Discourse) JSON API."""

from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Iterator

import requests

from .config import parse_date

log = logging.getLogger(__name__)


class DiscourseError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def topic_activity(topic: dict) -> datetime:
    """Latest activity time of a topic as listed in a topic list or search result."""
    value = topic.get("bumped_at") or topic.get("last_posted_at") or topic.get("created_at")
    return parse_date(value)


class Discourse:
    def __init__(self, base_url: str, user_agent: str, min_interval: float = 1.0,
                 posts_batch_size: int = 20, max_retries: int = 5):
        self.base_url = base_url.rstrip("/")
        self.min_interval = min_interval
        self.posts_batch_size = posts_batch_size
        self.max_retries = max_retries
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": user_agent, "Accept": "application/json"})
        self._last_request = 0.0
        self.request_count = 0

    def _throttle(self) -> None:
        wait = self.min_interval - (time.monotonic() - self._last_request)
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.monotonic()

    def get(self, path: str, params=None) -> dict:
        url = f"{self.base_url}{path}"
        for attempt in range(1, self.max_retries + 1):
            self._throttle()
            self.request_count += 1
            try:
                resp = self.session.get(url, params=params, timeout=30)
            except requests.RequestException as exc:
                if attempt == self.max_retries:
                    raise DiscourseError(f"GET {path} failed: {exc}") from exc
                time.sleep(2 ** attempt)
                continue
            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt == self.max_retries:
                    raise DiscourseError(f"GET {path} -> HTTP {resp.status_code}", resp.status_code)
                retry_after = resp.headers.get("Retry-After")
                delay = float(retry_after) if retry_after and retry_after.isdigit() else 2 ** attempt * 5
                log.warning("Chief Delphi HTTP %s on %s; retrying in %.0fs", resp.status_code, path, delay)
                time.sleep(delay)
                continue
            if resp.status_code != 200:
                raise DiscourseError(f"GET {path} -> HTTP {resp.status_code}", resp.status_code)
            return resp.json()
        raise DiscourseError(f"GET {path} failed")  # unreachable

    # --- categories -------------------------------------------------------

    def categories(self) -> list[dict]:
        """All categories, flattened, each with a `path` like /c/first/open-alliance/89."""
        data = self.get("/categories.json", {"include_subcategories": "true"})
        out: list[dict] = []

        def walk(cats: list[dict], parent: dict | None) -> None:
            for c in cats:
                slug_path = f"{parent['slug']}/{c['slug']}" if parent else c["slug"]
                out.append({"id": c["id"], "name": c["name"], "slug": c["slug"],
                            "path": f"/c/{slug_path}/{c['id']}"})
                walk(c.get("subcategory_list") or [], c)

        walk(data["category_list"]["categories"], None)
        return out

    # --- discovery --------------------------------------------------------

    def listing(self, path: str, cutoff: datetime, max_pages: int) -> Iterator[dict]:
        """Topics from a /c/... or /tag/... listing, newest activity first, until older than cutoff."""
        for page in range(max_pages):
            data = self.get(f"{path}.json", {"page": page} if page else None)
            tl = data.get("topic_list") or {}
            topics = tl.get("topics") or []
            yield from topics
            if not topics or not tl.get("more_topics_url"):
                return
            unpinned = [t for t in topics if not t.get("pinned")]
            if unpinned and all(topic_activity(t) < cutoff for t in unpinned):
                return

    def search_titles(self, query: str, cutoff: datetime, max_pages: int) -> Iterator[dict]:
        for page in range(1, max_pages + 1):
            data = self.get("/search.json", {"q": f"{query} in:title order:latest", "page": page})
            topics = data.get("topics") or []
            yield from topics
            more = (data.get("grouped_search_result") or {}).get("more_full_page_results")
            if not topics or not more:
                return
            if all(topic_activity(t) < cutoff for t in topics):
                return

    # --- topics and posts -------------------------------------------------

    def topic(self, topic_id: int) -> dict:
        return self.get(f"/t/{topic_id}.json")

    def posts(self, topic_id: int, post_ids: list[int]) -> list[dict]:
        params = [("post_ids[]", pid) for pid in post_ids]
        data = self.get(f"/t/{topic_id}/posts.json", params)
        return (data.get("post_stream") or {}).get("posts") or []

    def iter_posts_after(self, topic: dict, last_post_number: int) -> Iterator[dict]:
        """Yield posts with post_number > last_post_number, oldest first.

        Posts are fetched lazily in batches, so a run that stops early (message cap)
        does not download the rest of a long topic.
        """
        topic_id = topic["id"]
        stream: list[int] = topic["post_stream"]["stream"]
        cache: dict[int, dict] = {p["id"]: p for p in topic["post_stream"].get("posts") or []}
        size = self.posts_batch_size

        def ensure(ids: list[int]) -> None:
            missing = [i for i in ids if i not in cache]
            for start in range(0, len(missing), size):
                for p in self.posts(topic_id, missing[start:start + size]):
                    cache[p["id"]] = p

        # The stream is ordered by post_number. Walk back from the end until we reach
        # posts we have already mirrored, so incremental runs fetch only the tail.
        start = 0
        if last_post_number > 0:
            hi = len(stream)
            while hi > 0:
                lo = max(0, hi - size)
                ensure(stream[lo:hi])
                numbers = [cache[i]["post_number"] for i in stream[lo:hi] if i in cache]
                if numbers and min(numbers) <= last_post_number:
                    start = lo
                    break
                hi = lo

        for i in range(start, len(stream), size):
            chunk = stream[i:i + size]
            ensure(chunk)
            for pid in chunk:
                post = cache.get(pid)
                if post and post["post_number"] > last_post_number:
                    yield post
