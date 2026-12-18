"""Throttled Slack Web API client with a --dry-run mode."""

from __future__ import annotations

import logging
import re
import time
from typing import Sequence

import requests

log = logging.getLogger(__name__)

# Errors that will fail for every topic, so the run should stop instead of continuing.
FATAL_ERRORS = {
    "invalid_auth", "not_authed", "account_inactive", "token_revoked", "token_expired",
    "missing_scope", "channel_not_found", "not_in_channel", "is_archived",
}


# Slack allows up to 3,000 characters in one section block.
SECTION_LIMIT = 3000


class SlackError(RuntimeError):
    def __init__(self, method: str, error: str, details: list[str] | None = None):
        detail = f" ({'; '.join(details)})" if details else ""
        super().__init__(f"Slack {method} failed: {error}{detail}")
        self.error = error
        self.details = details or []
        self.fatal = error in FATAL_ERRORS

    def bad_block_indexes(self) -> set[int]:
        """Blocks Slack rejected, from messages like '... [json-pointer:/blocks/2/image_url]'."""
        return {int(m) for d in self.details for m in re.findall(r"/blocks/(\d+)", d)}


def _sections(text: str) -> list[dict]:
    """Split text into section blocks, breaking at line ends to stay under Slack's limit."""
    chunks, current = [], ""
    for line in text.split("\n"):
        while len(line) > SECTION_LIMIT:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:SECTION_LIMIT])
            line = line[SECTION_LIMIT:]
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > SECTION_LIMIT:
            chunks.append(current)
            current = line
        else:
            current = candidate
    if current:
        chunks.append(current)
    return [{"type": "section", "text": {"type": "mrkdwn", "text": c}} for c in chunks]


def _image_block(image) -> dict:
    return {
        "type": "image",
        "image_url": image.url,
        "alt_text": (image.alt or "Image from the Chief Delphi post")[:2000],
    }


class Slack:
    API = "https://slack.com/api/"

    def __init__(self, token: str | None, min_interval: float = 1.1, dry_run: bool = False,
                 max_retries: int = 5):
        self.dry_run = dry_run
        self.min_interval = min_interval
        self.max_retries = max_retries
        self.session = requests.Session()
        if token:
            self.session.headers["Authorization"] = f"Bearer {token}"
        self._last_call = 0.0
        self._dry_counter = 0

    def _throttle(self) -> None:
        wait = self.min_interval - (time.monotonic() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        self._last_call = time.monotonic()

    def _call(self, method: str, payload: dict) -> dict:
        for attempt in range(1, self.max_retries + 1):
            self._throttle()
            try:
                resp = self.session.post(self.API + method, json=payload, timeout=30)
            except requests.RequestException as exc:
                if attempt == self.max_retries:
                    raise SlackError(method, f"request failed: {exc}") from exc
                time.sleep(2 ** attempt)
                continue
            if resp.status_code == 429:
                delay = int(resp.headers.get("Retry-After", "30"))
                log.warning("Slack rate limited on %s; waiting %ss", method, delay)
                time.sleep(delay)
                continue
            if resp.status_code >= 500:
                if attempt == self.max_retries:
                    raise SlackError(method, f"HTTP {resp.status_code}")
                time.sleep(2 ** attempt)
                continue
            data = resp.json()
            if data.get("ok"):
                return data
            if data.get("error") == "ratelimited":
                time.sleep(int(resp.headers.get("Retry-After", "30")))
                continue
            details = (data.get("response_metadata") or {}).get("messages") or []
            raise SlackError(method, data.get("error", "unknown_error"), details)
        raise SlackError(method, "too many retries")

    def post_message(self, channel: str, text: str, thread_ts: str | None = None,
                     images: Sequence = ()) -> str:
        """Post a message; `images` (PostImage-like: url, full_url, alt) become image blocks.

        If Slack can't load an image, that image is dropped, linked in the text instead,
        and the message is sent again, so one bad image never loses the post.
        """
        images = list(images)
        if self.dry_run:
            self._dry_counter += 1
            ts = f"dry-run.{self._dry_counter:06d}"
            where = f"thread {thread_ts}" if thread_ts else "new parent"
            shown = "".join(f"\n[image block] {img.url}" for img in images)
            print(f"\n----- [DRY RUN] chat.postMessage -> {channel} ({where}) ts={ts}\n{text}{shown}")
            return ts

        while True:
            payload = {"channel": channel, "text": text, "unfurl_links": False, "unfurl_media": True}
            if thread_ts:
                payload["thread_ts"] = thread_ts
            sections = []
            if images:
                sections = _sections(text)
                payload["blocks"] = sections + [_image_block(img) for img in images]
            try:
                return self._call("chat.postMessage", payload)["ts"]
            except SlackError as exc:
                if exc.error != "invalid_blocks" or not images:
                    raise
                bad = {i - len(sections) for i in exc.bad_block_indexes()} & set(range(len(images)))
                failed = [images[i] for i in sorted(bad)] if bad else images
                log.warning("Slack could not show %d image(s); linking them instead: %s",
                            len(failed), ", ".join(img.url for img in failed))
                images = [img for img in images if img not in failed]
                links = "\n".join(f"<{img.full_url}|Image>" for img in failed)
                text = _insert_before_last_line(text, links)

    def update_message(self, channel: str, ts: str, text: str) -> None:
        if self.dry_run:
            print(f"\n----- [DRY RUN] chat.update -> {channel} ts={ts}\n{text}")
            return
        self._call("chat.update", {"channel": channel, "ts": ts, "text": text})


def _insert_before_last_line(text: str, extra: str) -> str:
    """Put `extra` just above the last line (the "View post" link)."""
    head, sep, last = text.rpartition("\n")
    return f"{head}\n{extra}\n{last}" if sep else f"{extra}\n{text}"
