"""Build the Slack text for parent messages and threaded replies."""

from __future__ import annotations

from .config import parse_date
from .matching import tag_names
from .mrkdwn import escape, first_image_url, html_to_mrkdwn, truncate


def fmt_datetime(value: str) -> str:
    return parse_date(value).strftime("%Y-%m-%d %H:%M UTC")


def fmt_date(value: str) -> str:
    return parse_date(value).strftime("%Y-%m-%d")


def topic_url(base_url: str, slug: str, topic_id: int) -> str:
    return f"{base_url}/t/{slug}/{topic_id}"


def post_url(base_url: str, slug: str, topic_id: int, post_number: int) -> str:
    return f"{base_url}/t/{slug}/{topic_id}/{post_number}"


def _label(text: str) -> str:
    return escape(text).replace("|", "/")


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
        f"*<{url}|{_label(topic['title'])}>*",
        f"*Team:* {escape(team or '—')}   *Category:* {escape(category_name or '—')}",
        f"*Tags:* {escape(tags)}",
        f"*Created:* {fmt_date(topic['created_at'])}",
        f"{posts_line}   *Latest activity:* {fmt_datetime(latest)}",
    ])


def reply_text(post: dict, topic_id: int, slug: str, base_url: str, max_chars: int) -> str:
    name = (post.get("name") or "").strip()
    username = post.get("username") or "unknown"
    author = f"*{escape(name)}* (@{escape(username)})" if name else f"*@{escape(username)}*"

    cooked = post.get("cooked") or ""
    body = truncate(html_to_mrkdwn(cooked, base_url), max_chars)
    image = first_image_url(cooked, base_url)
    link = post_url(base_url, slug, topic_id, post["post_number"])

    parts = [f"{author} · {fmt_datetime(post['created_at'])}"]
    if body:
        parts.append(body)
    if image:
        parts.append(image)
    parts.append(f"<{link}|View post #{post['post_number']} on Chief Delphi>")
    return "\n".join(parts)
