"""Load config.yaml into typed objects."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import yaml


@dataclass
class Group:
    name: str
    channel_env: str
    categories: list[str]
    tags: list[str]
    title_patterns: list[re.Pattern]
    search_queries: list[str]
    # Only mirror topics that name a team (number in the title or an frcNNNN tag).
    require_team: bool = False


@dataclass
class Rules:
    groups: list[Group]
    target_year: int
    excluded_years: list[int]
    cutoff: datetime
    skip_title_patterns: list[re.Pattern] = field(default_factory=list)
    # A topic with no year must also match one of these in its title (empty = no requirement).
    no_year_title_patterns: list[re.Pattern] = field(default_factory=list)
    exclude_categories: list[str] = field(default_factory=list)
    exclude_tags: list[str] = field(default_factory=list)
    exclude_title_patterns: list[re.Pattern] = field(default_factory=list)
    exclude_unless_title_patterns: list[re.Pattern] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.target_year_re = re.compile(rf"\b{self.target_year}\b")
        alternatives = "|".join(str(y) for y in self.excluded_years)
        self.excluded_year_re = re.compile(rf"\b(?:{alternatives})\b") if alternatives else None
        # Years treated as "not a team number" when guessing the team from a title.
        self.all_years = set(self.excluded_years) | {self.target_year}


@dataclass
class Config:
    base_url: str
    user_agent: str
    discourse_interval: float
    posts_batch_size: int
    max_pages_per_source: int
    slack_interval: float
    max_messages_per_run: int
    post_text_max_chars: int
    max_images_per_post: int
    state_file: str
    rules: Rules


def parse_date(value: str) -> datetime:
    """Parse a YYYY-MM-DD or ISO-8601 timestamp into an aware UTC datetime."""
    dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _patterns(values) -> list[re.Pattern]:
    return [re.compile(p, re.IGNORECASE) for p in values or []]


def build_rules(raw: dict) -> Rules:
    years = raw["years"]
    exclude = raw.get("exclude") or {}
    excluded = years["excluded_years"]
    groups = [
        Group(
            name=g["name"],
            channel_env=g["channel_env"],
            categories=list(g.get("categories") or []),
            tags=[t.lower() for t in g.get("tags") or []],
            title_patterns=_patterns(g.get("title_patterns")),
            search_queries=list(g.get("search_queries") or []),
            require_team=bool(g.get("require_team", False)),
        )
        for g in raw["groups"]
    ]
    return Rules(
        groups=groups,
        target_year=int(years["target_year"]),
        excluded_years=list(range(int(excluded["from"]), int(excluded["to"]) + 1)),
        cutoff=parse_date(years["cutoff_date"]),
        skip_title_patterns=_patterns(raw.get("skip_title_patterns")),
        no_year_title_patterns=_patterns(years.get("no_year_title_patterns")),
        exclude_categories=list(exclude.get("categories") or []),
        exclude_tags=[t.lower() for t in exclude.get("tags") or []],
        exclude_title_patterns=_patterns(exclude.get("title_patterns")),
        exclude_unless_title_patterns=_patterns(exclude.get("unless_title_patterns")),
    )


def load_config(path: str | Path) -> Config:
    raw = yaml.safe_load(Path(path).read_text())
    d = raw["discourse"]
    s = raw["slack"]
    return Config(
        base_url=d["base_url"].rstrip("/"),
        user_agent=d["user_agent"],
        discourse_interval=float(d.get("min_interval_seconds", 1.0)),
        posts_batch_size=int(d.get("posts_batch_size", 20)),
        max_pages_per_source=int(d.get("max_pages_per_source", 25)),
        slack_interval=float(s.get("min_interval_seconds", 1.1)),
        max_messages_per_run=int(s.get("max_messages_per_run", 300)),
        post_text_max_chars=int(s.get("post_text_max_chars", 1500)),
        max_images_per_post=int(s.get("max_images_per_post", 4)),
        state_file=raw.get("state_file", "state.json"),
        rules=build_rules(raw),
    )
