"""Entry point: discover matching topics and mirror their posts into Slack threads."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from dataclasses import dataclass, field

from .config import Config, load_config, parse_date
from .discourse import Discourse, DiscourseError
from .formatting import parent_text, reply_text
from .matching import extract_team, match_topic
from .slack import Slack, SlackError
from .state import State

log = logging.getLogger("cd_slack_mirror")

REGULAR_POST = 1  # Discourse post_type; others are small actions, moderator notes, whispers


class ConfigError(RuntimeError):
    pass


@dataclass
class Stats:
    candidates: int = 0
    matched: dict[str, int] = field(default_factory=dict)
    new_topics: int = 0
    replies: int = 0
    messages: int = 0
    errors: int = 0
    deferred_topics: int = 0


class Syncer:
    def __init__(self, cfg: Config, discourse: Discourse, slack: Slack, state: State,
                 channels: dict[str, str], max_messages: int):
        self.cfg = cfg
        self.dc = discourse
        self.slack = slack
        self.state = state
        self.channels = channels
        self.max_messages = max_messages
        self.stats = Stats()
        self.category_names: dict[int, str] = {}

    # --- budget -----------------------------------------------------------

    @property
    def budget_left(self) -> int:
        return self.max_messages - self.stats.messages

    def _post(self, channel: str, text: str, thread_ts: str | None = None) -> str:
        ts = self.slack.post_message(channel, text, thread_ts)
        self.stats.messages += 1
        return ts

    # --- discovery --------------------------------------------------------

    def discover(self) -> dict[int, dict]:
        categories = self.dc.categories()
        self.category_names = {c["id"]: c["name"] for c in categories}
        by_name = {c["name"].casefold(): c for c in categories}

        sources: list[tuple[str, str]] = []
        for group in self.cfg.rules.groups:
            for name in group.categories:
                cat = by_name.get(name.casefold())
                if cat is None:
                    raise ConfigError(
                        f"Category {name!r} not found on Chief Delphi. "
                        f"Known categories: {', '.join(sorted(c['name'] for c in categories))}"
                    )
                log.info("Category %r is id %s (%s)", cat["name"], cat["id"], cat["path"])
                sources.append(("listing", cat["path"]))
        for group in self.cfg.rules.groups:
            sources += [("listing", f"/tag/{tag}") for tag in group.tags]
        for group in self.cfg.rules.groups:
            sources += [("search", q) for q in group.search_queries]

        cutoff = self.cfg.rules.cutoff
        pages = self.cfg.max_pages_per_source
        found: dict[int, dict] = {}
        for kind, arg in sources:
            count = 0
            try:
                it = (self.dc.listing(arg, cutoff, pages) if kind == "listing"
                      else self.dc.search_titles(arg, cutoff, pages))
                for t in it:
                    count += 1
                    prev = found.get(t["id"])
                    if prev is None or t.get("highest_post_number", 0) > prev.get("highest_post_number", 0):
                        found[t["id"]] = t
            except DiscourseError as exc:
                self.stats.errors += 1
                log.warning("Discovery source %s %r failed: %s", kind, arg, exc)
            log.info("Discovery %s %r: %d topics", kind, arg, count)
        self.stats.candidates = len(found)
        return found

    def select(self, found: dict[int, dict]) -> list[tuple[dict, str | None]]:
        """Matching topics, already-mirrored ones first, then new ones oldest first."""
        existing, new = [], []
        for t in found.values():
            category = self.category_names.get(t.get("category_id"))
            group = match_topic(t["title"], t.get("tags"), category, t["created_at"], self.cfg.rules)
            if self.state.get(t["id"]):
                # Already mirrored: keep following it even if an edit changed its title/tags.
                existing.append((t, group))
            elif group:
                new.append((t, group))
            if group:
                self.stats.matched[group] = self.stats.matched.get(group, 0) + 1
        existing.sort(key=lambda tg: tg[0]["id"])
        new.sort(key=lambda tg: parse_date(tg[0]["created_at"]))
        return existing + new

    # --- mirroring --------------------------------------------------------

    def sync_topic(self, listed: dict, group: str | None) -> None:
        topic_id = listed["id"]
        entry = self.state.get(topic_id)
        if entry and listed.get("highest_post_number", 0) <= entry["last_post_number"]:
            return  # nothing new since last run; no need to fetch the topic
        if self.budget_left <= 0:
            self.stats.deferred_topics += 1
            return

        topic = self.dc.topic(topic_id)
        category = self.category_names.get(topic.get("category_id"))
        team = extract_team(topic["title"], topic.get("tags"), self.cfg.rules)
        base = self.cfg.base_url
        is_new = entry is None

        if is_new:
            channel = self.channels[group]
            log.info("New %s topic %s: %s", group, topic_id, topic["title"])
            ts = self._post(channel, parent_text(topic, base, category, team))
            self.state.set(topic_id, channel, ts, 0)
            self.state.save()
            self.stats.new_topics += 1
            entry = self.state.get(topic_id)

        channel, thread_ts, last = entry["channel"], entry["thread_ts"], entry["last_post_number"]
        posted = 0
        for post in self.dc.iter_posts_after(topic, last):
            if post.get("post_type", REGULAR_POST) != REGULAR_POST:
                last = post["post_number"]  # skip small actions but move past them
                self.state.set(topic_id, channel, thread_ts, last)
                continue
            if self.budget_left <= 0:
                self.stats.deferred_topics += 1
                break
            text = reply_text(post, topic_id, topic["slug"], base, self.cfg.post_text_max_chars)
            self._post(channel, text, thread_ts)
            posted += 1
            last = post["post_number"]
            self.state.set(topic_id, channel, thread_ts, last)
            self.state.save()
        self.state.save()
        self.stats.replies += posted

        if posted or is_new:
            self.slack.update_message(channel, thread_ts,
                                      parent_text(topic, base, category, team, mirrored_through=last))
        if posted:
            log.info("Topic %s: mirrored %d post(s), now through #%d", topic_id, posted, last)

    def run(self) -> Stats:
        found = self.discover()
        selected = self.select(found)
        log.info("%d candidate topics, %d to consider (%s)", len(found), len(selected),
                 ", ".join(f"{k}={v}" for k, v in sorted(self.stats.matched.items())) or "none")
        for listed, group in selected:
            try:
                self.sync_topic(listed, group)
            except SlackError as exc:
                if exc.fatal:
                    raise
                self.stats.errors += 1
                log.error("Topic %s: %s", listed["id"], exc)
            except DiscourseError as exc:
                self.stats.errors += 1
                log.error("Topic %s: %s", listed["id"], exc)
        return self.stats


def resolve_channels(cfg: Config, dry_run: bool) -> dict[str, str]:
    channels = {}
    for group in cfg.rules.groups:
        value = os.environ.get(group.channel_env, "").strip()
        if not value:
            if not dry_run:
                raise ConfigError(f"Environment variable {group.channel_env} is not set")
            value = f"${group.channel_env}"
        channels[group.name] = value
    return channels


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m cd_slack_mirror",
                                 description="Mirror Chief Delphi threads into Slack threads.")
    ap.add_argument("--dry-run", action="store_true",
                    help="print Slack messages instead of sending them; never writes state")
    ap.add_argument("--config", default="config.yaml", help="path to config.yaml")
    ap.add_argument("--max-messages", type=int, help="override slack.max_messages_per_run")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr)
    logging.getLogger("urllib3").setLevel(logging.WARNING)

    cfg = load_config(args.config)
    token = os.environ.get("SLACK_BOT_TOKEN", "").strip()
    try:
        if not token and not args.dry_run:
            raise ConfigError("Environment variable SLACK_BOT_TOKEN is not set")
        channels = resolve_channels(cfg, args.dry_run)
        syncer = Syncer(
            cfg,
            Discourse(cfg.base_url, cfg.user_agent, cfg.discourse_interval, cfg.posts_batch_size),
            Slack(token, cfg.slack_interval, dry_run=args.dry_run),
            State(cfg.state_file, read_only=args.dry_run),
            channels,
            args.max_messages if args.max_messages is not None else cfg.max_messages_per_run,
        )
        stats = syncer.run()
    except (ConfigError, SlackError) as exc:
        log.error("%s", exc)
        return 2

    log.info(
        "Done%s: %d new topic(s), %d repl(ies), %d/%d Slack messages, %d topic(s) deferred "
        "to the next run, %d Chief Delphi requests, %d error(s)",
        " (dry run)" if args.dry_run else "", stats.new_topics, stats.replies, stats.messages,
        syncer.max_messages, stats.deferred_topics, syncer.dc.request_count, stats.errors,
    )
    return 1 if stats.errors else 0
