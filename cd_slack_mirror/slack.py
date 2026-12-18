"""Throttled Slack Web API client with a --dry-run mode."""

from __future__ import annotations

import logging
import time

import requests

log = logging.getLogger(__name__)

# Errors that will fail for every topic, so the run should stop instead of continuing.
FATAL_ERRORS = {
    "invalid_auth", "not_authed", "account_inactive", "token_revoked", "token_expired",
    "missing_scope", "channel_not_found", "not_in_channel", "is_archived",
}


class SlackError(RuntimeError):
    def __init__(self, method: str, error: str):
        super().__init__(f"Slack {method} failed: {error}")
        self.error = error
        self.fatal = error in FATAL_ERRORS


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
            raise SlackError(method, data.get("error", "unknown_error"))
        raise SlackError(method, "too many retries")

    def post_message(self, channel: str, text: str, thread_ts: str | None = None) -> str:
        if self.dry_run:
            self._dry_counter += 1
            ts = f"dry-run.{self._dry_counter:06d}"
            where = f"thread {thread_ts}" if thread_ts else "new parent"
            print(f"\n----- [DRY RUN] chat.postMessage -> {channel} ({where}) ts={ts}\n{text}")
            return ts
        payload = {"channel": channel, "text": text, "unfurl_links": False, "unfurl_media": True}
        if thread_ts:
            payload["thread_ts"] = thread_ts
        return self._call("chat.postMessage", payload)["ts"]

    def update_message(self, channel: str, ts: str, text: str) -> None:
        if self.dry_run:
            print(f"\n----- [DRY RUN] chat.update -> {channel} ts={ts}\n{text}")
            return
        self._call("chat.update", {"channel": channel, "ts": ts, "text": text})
