"""Convert Discourse "cooked" HTML into Slack mrkdwn."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup, NavigableString, Tag

# Images that are decoration, not content.
_SKIP_IMG_CLASSES = {"emoji", "avatar", "site-icon", "onebox-avatar", "thumbnail", "youtube-thumbnail"}

# File types Slack can show in an image block. Other types are posted as links instead.
_SLACK_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif"}


def escape(text: str) -> str:
    """Slack requires &, < and > to be escaped in message text."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# "|" ends the URL part of a Slack <url|label> link, so labels use a look-alike character.
PIPE_LOOKALIKE = "\u01c0"  # ǀ


def link_label(text: str) -> str:
    """Make already-escaped text safe to use as the label of a Slack <url|label> link."""
    return text.replace("|", PIPE_LOOKALIKE).replace(">", "&gt;").replace("<", "&lt;").strip()


def _wrap(marker: str, inner: str) -> str:
    stripped = inner.strip()
    if not stripped:
        return inner
    lead = inner[: len(inner) - len(inner.lstrip())]
    trail = inner[len(inner.rstrip()) :]
    return f"{lead}{marker}{stripped}{marker}{trail}"


def _quote(text: str) -> str:
    lines = text.strip("\n").splitlines()
    return "\n".join(f"> {line}" if line.strip() else ">" for line in lines)


class _Converter:
    def __init__(self, base_url: str):
        self.base_url = base_url
        # Code blocks are swapped out for placeholders so whitespace cleanup can't touch them.
        self.preserved: list[str] = []

    def preserve(self, text: str) -> str:
        self.preserved.append(text)
        return f"\x00{len(self.preserved) - 1}\x00"

    def restore(self, text: str) -> str:
        return re.sub("\x00(\\d+)\x00", lambda m: self.preserved[int(m.group(1))], text)

    def abs_url(self, url: str) -> str:
        return urljoin(self.base_url + "/", url)

    def children(self, node: Tag) -> str:
        return "".join(self.convert(c) for c in node.children)

    def convert(self, node) -> str:
        if isinstance(node, NavigableString):
            if node.__class__.__name__ in ("Comment", "Doctype", "Declaration"):
                return ""
            return escape(re.sub(r"\s+", " ", str(node)))
        if not isinstance(node, Tag):
            return ""

        name = node.name
        classes = set(node.get("class") or [])

        if name in ("script", "style", "noscript"):
            return ""
        if name == "br":
            return "\n"
        if name == "hr":
            return "\n———\n"
        if name in ("strong", "b"):
            return _wrap("*", self.children(node))
        if name in ("em", "i"):
            return _wrap("_", self.children(node))
        if name in ("s", "del", "strike"):
            return _wrap("~", self.children(node))
        if name == "code":
            return f"`{escape(node.get_text())}`"
        if name == "pre":
            code = escape(node.get_text().strip("\n"))
            return "\n" + self.preserve(f"```\n{code}\n```") + "\n"
        if name == "img":
            if classes & {"emoji"}:
                return node.get("alt") or node.get("title") or ""
            return ""
        if name == "div" and "lightbox-wrapper" in classes:
            return ""  # images are reported separately as the post's first image
        if name == "div" and "poll" in classes:
            return "\n[poll — see post]\n"
        if name == "a":
            return self.anchor(node, classes)
        if name in ("h1", "h2", "h3", "h4", "h5", "h6"):
            return f"\n\n*{self.children(node).strip()}*\n\n"
        if name == "p":
            return f"\n\n{self.children(node).strip()}\n\n"
        if name == "blockquote":
            return f"\n\n{_quote(self.block(node))}\n\n"
        if name == "aside" and "quote" in classes:
            return self.discourse_quote(node)
        if name == "aside" and "onebox" in classes:
            return self.onebox(node)
        if name in ("ul", "ol"):
            return self.list(node, ordered=name == "ol")
        if name == "li":
            return self.children(node).strip()
        if name == "summary":
            return f"\n*{self.children(node).strip()}*\n"
        if name in ("div", "details", "section", "table", "tr", "aside"):
            return f"\n{self.children(node)}\n"
        if name in ("td", "th"):
            return self.children(node).strip() + "  "
        return self.children(node)

    def block(self, node: Tag) -> str:
        return _tidy(self.children(node))

    def anchor(self, node: Tag, classes: set[str]) -> str:
        text = self.children(node).strip()
        href = node.get("href")
        if "mention" in classes or "hashtag" in classes or "hashtag-cooked" in classes:
            return node.get_text()
        if not href or href.startswith("#"):
            return text
        url = self.abs_url(href)
        if not text or text == url or text == escape(url):
            return f"<{url}>"
        return f"<{url}|{link_label(text)}>"

    def discourse_quote(self, node: Tag) -> str:
        title = node.find(class_="title")
        who = title.get_text(" ", strip=True).rstrip(":") if title else ""
        body = node.find("blockquote")
        text = self.block(body) if body else ""
        header = f"_{escape(who)} wrote:_\n" if who else ""
        return f"\n\n{_quote(header + text)}\n\n"

    def onebox(self, node: Tag) -> str:
        src = node.get("data-onebox-src")
        link = node.find("a", href=True)
        url = self.abs_url(src or (link["href"] if link else ""))
        heading = node.find(["h3", "h4"])
        label = heading.get_text(" ", strip=True) if heading else ""
        if not url.strip("/"):
            return ""
        return f"\n<{url}|{link_label(escape(label))}>\n" if label else f"\n<{url}>\n"

    def list(self, node: Tag, ordered: bool) -> str:
        items = [c for c in node.children if isinstance(c, Tag) and c.name == "li"]
        lines = []
        for i, li in enumerate(items, 1):
            bullet = f"{i}." if ordered else "•"
            text = _tidy(self.convert(li)).replace("\n", "\n\u2003\u2003")
            lines.append(f"{bullet} {text}")
        return "\n" + "\n".join(lines) + "\n"


def _tidy(text: str) -> str:
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n[ \t]+", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def html_to_mrkdwn(html: str, base_url: str) -> str:
    soup = BeautifulSoup(html or "", "html.parser")
    conv = _Converter(base_url)
    return conv.restore(_tidy(conv.children(soup)))


@dataclass
class PostImage:
    url: str       # what Slack displays: Discourse's resized copy when there is one
    full_url: str  # the original upload, linked when Slack can't display the image
    alt: str = ""

    @property
    def slack_can_show(self) -> bool:
        path = urlparse(self.url).path.lower()
        ext = path[path.rfind("."):] if "." in path.rsplit("/", 1)[-1] else ""
        return ext == "" or ext in _SLACK_IMAGE_EXTS


def _is_preview(class_value) -> bool:
    return bool(class_value) and ("onebox" in class_value or "lazy-video" in class_value)


def post_images(html: str, base_url: str) -> list[PostImage]:
    """Content images of a post, in order: no emoji, avatars, quoted posts or link previews."""
    soup = BeautifulSoup(html or "", "html.parser")
    images: list[PostImage] = []
    seen: set[str] = set()
    for img in soup.find_all("img"):
        if set(img.get("class") or []) & _SKIP_IMG_CLASSES:
            continue
        if img.find_parent("aside", class_="quote") or img.find_parent(class_=_is_preview):
            continue
        src = img.get("src") or ""
        if not src or src.startswith("data:"):
            continue
        lightbox = img.find_parent("a", class_="lightbox")
        url = urljoin(base_url + "/", src)
        full_url = urljoin(base_url + "/", (lightbox.get("href") if lightbox else None) or src)
        if full_url in seen:
            continue
        seen.add(full_url)
        images.append(PostImage(url=url, full_url=full_url, alt=(img.get("alt") or "").strip()))
    return images


def truncate(text: str, limit: int) -> str:
    """Cut text near `limit` characters on a word boundary, never inside a <link>."""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    # Don't leave a Slack link or entity half-open.
    if cut.rfind("<") > cut.rfind(">"):
        cut = cut[: cut.rfind("<")]
    if cut.rfind("&") > cut.rfind(";"):
        cut = cut[: cut.rfind("&")]
    space = max(cut.rfind(" "), cut.rfind("\n"))
    if space > limit * 0.8:
        cut = cut[:space]
    cut = cut.rstrip()
    # Close an unterminated code block so the rest of the message renders normally.
    if cut.count("```") % 2:
        cut += "\n```"
    return cut + " …"
