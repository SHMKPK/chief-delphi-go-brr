"""Build the Slack text for parent messages and threaded replies."""

from __future__ import annotations

from dataclasses import dataclass, field

from .config import parse_date
from .matching import tag_names
from .mrkdwn import PostImage, escape, html_to_mrkdwn, link_label, post_images, truncate


def fmt_datetime(value: str) -> str:
    return parse_date(value).strftime("%Y-%m-%d %H:%M UTC")


def fmt_date(value: str) -> str:
    return parse_date(value).strftime("%Y-%m-%d")


def _unix(value: str) -> int:
    return int(parse_date(value).timestamp())


# Slack renders <!date^...> in each reader's own time zone; the text after "|" is the
# fallback for places that can't (notifications, some integrations).
def slack_datetime(value: str) -> str:
    """e.g. "Jun 4, 2026 at 4:13 PM" (or "Today at …") in the reader's time zone."""
    return f"<!date^{_unix(value)}^{{date_short_pretty}} at {{time}}|{fmt_datetime(value)}>"


def slack_date(value: str) -> str:
    """e.g. "May 3, 2026" in the reader's time zone."""
    return f"<!date^{_unix(value)}^{{date_short}}|{fmt_date(value)}>"


def topic_url(base_url: str, slug: str, topic_id: int) -> str:
    return f"{base_url}/t/{slug}/{topic_id}"


def post_url(base_url: str, slug: str, topic_id: int, post_number: int) -> str:
    return f"{base_url}/t/{slug}/{topic_id}/{post_number}"


def parent_text(topic: dict, base_url: str, category_name: str | None, team: str | None,
                mirrored_through: int | None = None) -> str:
    url = topic_url(base_url, topic["slug"], topic["id"])
    tags = ", ".join(tag_names(topic.get("tags"))) or "—"
    posts = topic.get("posts_count", 0)
    highest = topic.get("highest_post_number", posts)
    latest = topic.get("last_posted_at") or topic.get("bumped_at") or topic["created_at"]

    posts_line = f"*Posts:* {posts}"
    if mirrored_through is not None and mirrored_through < highest:
        posts_line += f" (mirrored through #{mirrored_through}; more on the next run)"

    return "\n".join([
        f"*<{url}|{link_label(escape(topic['title']))}>*",
        f"*Team:* {escape(team or '—')}   *Category:* {escape(category_name or '—')}",
        f"*Tags:* {escape(tags)}",
        f"*Created:* {slack_date(topic['created_at'])}",
        f"{posts_line}   *Latest activity:* {slack_datetime(latest)}",
    ])


@dataclass
class Reply:
    text: str
    images: list[PostImage] = field(default_factory=list)  # shown as Slack image blocks


def reply_message(post: dict, topic_id: int, slug: str, base_url: str, max_chars: int,
                  max_images: int = 4) -> Reply:
    name = (post.get("name") or "").strip()
    username = post.get("username") or "unknown"
    author = f"*{escape(name)}* (@{escape(username)})" if name else f"*@{escape(username)}*"

    cooked = post.get("cooked") or ""
    body = truncate(html_to_mrkdwn(cooked, base_url), max_chars)
    link = post_url(base_url, slug, topic_id, post["post_number"])

    all_images = post_images(cooked, base_url)
    shown = all_images[:max_images]
    blocks = [img for img in shown if img.slack_can_show]
    as_links = [img for img in shown if not img.slack_can_show]  # e.g. .webp, which Slack can't display
    hidden = len(all_images) - len(shown)

    parts = [f"{author} · {slack_datetime(post['created_at'])}"]
    if body:
        parts.append(body)
    parts += [f"<{img.full_url}|Image>" for img in as_links]
    if hidden:
        plural = "image" if hidden == 1 else "images"
        parts.append(f"_+{hidden} more {plural} on Chief Delphi_")
    parts.append(f"<{link}|View post #{post['post_number']} on Chief Delphi>")
    return Reply(text="\n".join(parts), images=blocks)
