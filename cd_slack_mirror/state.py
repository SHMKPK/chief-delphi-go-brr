"""state.json: topic_id -> {channel, thread_ts, last_post_number}."""

from __future__ import annotations

import json
import os
from pathlib import Path


class State:
    def __init__(self, path: str | Path, read_only: bool = False):
        self.path = Path(path)
        self.read_only = read_only
        self.topics: dict[str, dict] = {}
        if self.path.exists() and self.path.read_text().strip():
            self.topics = json.loads(self.path.read_text())

    def get(self, topic_id: int) -> dict | None:
        return self.topics.get(str(topic_id))

    def set(self, topic_id: int, channel: str, thread_ts: str, last_post_number: int) -> None:
        self.topics[str(topic_id)] = {
            "channel": channel,
            "thread_ts": thread_ts,
            "last_post_number": last_post_number,
        }

    def save(self) -> None:
        if self.read_only:
            return
        ordered = dict(sorted(self.topics.items(), key=lambda kv: int(kv[0])))
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(ordered, indent=2) + "\n")
        os.replace(tmp, self.path)  # atomic, so an interrupted run never leaves a torn file
