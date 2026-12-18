"""Topic matching: group rules, year filter, skip rules and team extraction."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Iterable

from .config import Group, Rules, parse_date


def tag_names(tags: Iterable | None) -> list[str]:
    """Discourse returns tags as strings or as {"id", "name", "slug"} objects."""
    names = []
    for t in tags or []:
        if isinstance(t, dict):
            t = t.get("name") or t.get("slug") or ""
        if t:
            names.append(str(t))
    return names


def should_skip(title: str, rules: Rules) -> bool:
    return any(p.search(title) for p in rules.skip_title_patterns)


def is_excluded(title: str, tags: list[str], category_name: str | None, rules: Rules) -> bool:
    """True if the exclude rules drop this topic (e.g. FTC threads)."""
    hit = (
        (category_name and category_name.casefold() in {c.casefold() for c in rules.exclude_categories})
        or bool({t.lower() for t in tags} & set(rules.exclude_tags))
        or any(p.search(title) for p in rules.exclude_title_patterns)
    )
    if not hit:
        return False
    return not any(p.search(title) for p in rules.exclude_unless_title_patterns)


def group_matches(group: Group, title: str, tags: list[str], category_name: str | None) -> bool:
    if category_name and category_name.casefold() in {c.casefold() for c in group.categories}:
        return True
    lowered = {t.lower() for t in tags}
    if lowered & set(group.tags):
        return True
    return any(p.search(title) for p in group.title_patterns)


def classify(title: str, tags: list[str], category_name: str | None, rules: Rules) -> str | None:
    """Return the first matching group's name (groups are in priority order), else None."""
    for group in rules.groups:
        if group_matches(group, title, tags, category_name):
            return group.name
    return None


def year_allowed(title: str, tags: list[str], created_at: datetime | str, rules: Rules) -> bool:
    fields = [title, *tags]
    if any(rules.target_year_re.search(f) for f in fields):
        return True
    if rules.excluded_year_re and any(rules.excluded_year_re.search(f) for f in fields):
        return False
    if rules.no_year_title_patterns and not any(p.search(title) for p in rules.no_year_title_patterns):
        return False
    if isinstance(created_at, str):
        created_at = parse_date(created_at)
    return created_at >= rules.cutoff


def match_topic(
    title: str,
    tags: Iterable | None,
    category_name: str | None,
    created_at: datetime | str,
    rules: Rules,
) -> str | None:
    """Full decision for one topic: group name if it should be mirrored, else None."""
    names = tag_names(tags)
    if should_skip(title, rules) or is_excluded(title, names, category_name, rules):
        return None
    group = classify(title, names, category_name, rules)
    if group is None:
        return None
    if not year_allowed(title, names, created_at, rules):
        return None
    if _group(rules, group).require_team and extract_team(title, names, rules) is None:
        return None  # e.g. a discussion *about* build threads rather than a team's thread
    return group


def _group(rules: Rules, name: str) -> Group:
    return next(g for g in rules.groups if g.name == name)


_FRC_TAG_RE = re.compile(r"^frc(\d{1,5})$", re.IGNORECASE)
_FRC_TITLE_RE = re.compile(r"\b(?:frc|team)\s*#?\s*(\d{1,5})\b", re.IGNORECASE)
_NUMBER_RE = re.compile(r"\b(\d{1,5})\b(?!\s*days?\b)", re.IGNORECASE)


def extract_team(title: str, tags: Iterable | None, rules: Rules) -> str | None:
    """Best guess at the team number: an frcNNNN tag, else a number in the title.

    Title numbers that look like years (2015 through the target year) are ignored,
    as is the "3" in "Robot in 3 Days".
    """
    for name in tag_names(tags):
        m = _FRC_TAG_RE.match(name)
        if m:
            return m.group(1)
    for regex in (_FRC_TITLE_RE, _NUMBER_RE):
        for m in regex.finditer(title):
            if int(m.group(1)) not in rules.all_years:
                return m.group(1)
    return None
