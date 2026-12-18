from datetime import datetime, timezone
from pathlib import Path

import pytest

from cd_slack_mirror.config import load_config
from cd_slack_mirror.matching import (
    classify,
    extract_team,
    is_excluded,
    match_topic,
    should_skip,
    year_allowed,
)

ROOT = Path(__file__).resolve().parent.parent
RULES = load_config(ROOT / "config.yaml").rules

# Created after the cutoff, so only the year-in-title rules decide these.
RECENT = "2026-11-01T00:00:00.000Z"
OLD = "2026-01-15T00:00:00.000Z"


# --- the titles from the spec ---------------------------------------------

@pytest.mark.parametrize(
    "title, group",
    [
        ("FRC Team 1710 | 2027 Build Thread | Open Alliance", "build"),
        ("2102 Build Thread 2026-2027 Open Alliance", "build"),
        ("Ri3D at LSSU 2027 Build Thread", "ri3d"),  # matches both; RI3D wins
    ],
)
def test_spec_titles_pass(title, group):
    assert match_topic(title, [], None, RECENT, RULES) == group
    # The year is in the title, so creation date doesn't matter.
    assert match_topic(title, [], None, OLD, RULES) == group


@pytest.mark.parametrize(
    "title",
    [
        "Spectrum 3847 | Build Blog 2026",
        "FRC 3061 Huskie Robotics | 2026 Preseason Build Thread",
        "Ri3D at Penn State 2026 Build Thread",
    ],
)
def test_spec_titles_fail(title):
    # They do match a group by title, but the year filter rejects them.
    assert classify(title, [], None, RULES) is not None
    assert match_topic(title, [], None, RECENT, RULES) is None


# --- group rules ------------------------------------------------------------

def test_ri3d_by_category():
    assert classify("Our robot", [], "Robot in 3 Days (RI3D)", RULES) == "ri3d"


def test_build_by_category():
    assert classify("Team 9999 updates", [], "FRC Open Alliance", RULES) == "build"


@pytest.mark.parametrize("tag", ["ri3d", "ri3drobotin3days", "RI3D"])
def test_ri3d_by_tag(tag):
    assert classify("Weekend project", [tag], None, RULES) == "ri3d"


@pytest.mark.parametrize("tag", ["openalliance", "build-blog"])
def test_build_by_tag(tag):
    assert classify("Weekend project", [tag], None, RULES) == "build"


def test_tags_as_discourse_objects():
    tags = [{"id": 1, "name": "openalliance", "slug": "openalliance"}]
    assert match_topic("Team 9999 updates 2027", tags, None, RECENT, RULES) == "build"


@pytest.mark.parametrize(
    "title",
    ["Robot In 3 Days 2027", "RI3D kickoff", "Our ri3d robot"],
)
def test_ri3d_by_title(title):
    assert classify(title, [], None, RULES) == "ri3d"


@pytest.mark.parametrize(
    "title",
    ["Team 254 OA thread", "OPEN ALLIANCE updates", "My build thread", "Build Blog!"],
)
def test_build_by_title(title):
    assert classify(title, [], None, RULES) == "build"


@pytest.mark.parametrize(
    "title",
    ["Oak Ridge robotics", "Full Onshape OAuth integration", "LOAD testing", "Ri3Dish"],
)
def test_whole_word_title_patterns(title):
    assert classify(title, [], None, RULES) is None


def test_ri3d_wins_over_build_by_tag_and_category():
    assert classify("Our thread", ["ri3d"], "FRC Open Alliance", RULES) == "ri3d"
    assert classify("Our thread", ["openalliance"], "Robot in 3 Days (RI3D)", RULES) == "ri3d"


def test_unrelated_topic():
    assert match_topic("Swerve module question", [], "Technical Discussion", RECENT, RULES) is None


# --- year filter ----------------------------------------------------------

def test_target_year_in_tags_includes():
    assert year_allowed("Team 1234 Build Thread", ["2027"], OLD, RULES)


def test_target_year_beats_other_year():
    assert year_allowed("Build Thread 2026-2027", [], OLD, RULES)
    assert year_allowed("Build Thread 2026", ["2027"], OLD, RULES)


@pytest.mark.parametrize("year", [2015, 2020, 2026])
def test_other_year_in_title_excludes(year):
    assert not year_allowed(f"Build Thread {year}", [], RECENT, RULES)


def test_other_year_in_tags_excludes():
    assert not year_allowed("Team 1234 Build Thread", ["2026", "rebuilt"], RECENT, RULES)


def test_years_outside_range_are_ignored():
    assert year_allowed("Build Thread 2014", [], RECENT, RULES)
    assert not year_allowed("Build Thread 2014", [], OLD, RULES)


def test_no_year_uses_cutoff_date():
    assert year_allowed("Team 1234 Build Thread", [], "2026-04-01T00:00:00.000Z", RULES)
    assert year_allowed("Team 1234 Build Thread", [], RECENT, RULES)
    assert not year_allowed("Team 1234 Build Thread", [], "2026-03-31T23:59:59.000Z", RULES)


def test_cutoff_accepts_datetime():
    assert year_allowed("x build thread", [], datetime(2026, 5, 1, tzinfo=timezone.utc), RULES)


@pytest.mark.parametrize("text", ["frc2022", "12027", "team2026"])
def test_years_must_be_whole_words(text):
    # Neither the target year nor an excluded year is found inside a longer token.
    assert not year_allowed(f"Build Thread {text}", [], OLD, RULES)
    assert year_allowed(f"Build Thread {text}", [], RECENT, RULES)


def test_year_tag_inside_team_tag_is_not_a_year():
    assert year_allowed("Build Thread", ["frc2022"], RECENT, RULES)


# --- no-year topics need a build phrase in the title -------------------------

@pytest.mark.parametrize(
    "title, category, tags",
    [
        ("Driver Laptop Recommendations?", "FRC Open Alliance", ["driverstation", "laptop"]),
        ("[Split Thread] How Should Open Alliance Evolve?", "FRC Open Alliance", []),
        ("Some OA Plugin Testing", "CD Forum Support", []),
        ("Onefinity Elite Gen 2 Foreman CNC Build", "Manufacturing", ["build-blog", "cnc"]),
        ("Competitive Concept Research Project", "Technical Discussion", ["ri3d", "kitbot"]),
    ],
)
def test_no_year_discussions_dropped(title, category, tags):
    assert classify(title, tags, category, RULES) is not None  # still in a group...
    assert match_topic(title, tags, category, RECENT, RULES) is None  # ...but dropped


@pytest.mark.parametrize(
    "title, group",
    [
        ("Tigerbots 2183 Build Thread, 720 Degree Turret", "build"),
        ("GalacTech 4926 - OA Build Blog", "build"),
        ("Introducing Ri3D at UF – A New Robot in 3 Days Team!", "ri3d"),
    ],
)
def test_no_year_with_build_phrase_kept(title, group):
    assert match_topic(title, [], None, RECENT, RULES) == group
    assert match_topic(title, [], None, OLD, RULES) is None  # cutoff still applies


def test_year_topics_do_not_need_a_build_phrase():
    assert match_topic("Team 2980 2027 Open Source Thread", [], "FRC Open Alliance", OLD, RULES) == "build"


# --- FTC exclusion ----------------------------------------------------------

@pytest.mark.parametrize(
    "title, category, tags",
    [
        ("FTC 23414 The Pinions 2026-2027 Build Thread", "FTC Open Alliance", []),
        ("12736: Electric Mayhem Green, 2026-27 Build Thread", "FTC Open Alliance", ["ftc", "2027"]),
        ("FTC 14343 Escape Velocity BIOBUZZ Build Thread", "FIRST Tech Challenge", []),
        ("VOLTEC 21802 & 23481| FTC Build Thread | 2026-2027 BioBuzz", None, ["frc6647"]),
        ("Team 12345 | 2027 Build Thread", "General Forum", ["ftc"]),
    ],
)
def test_ftc_threads_excluded(title, category, tags):
    assert is_excluded(title, tags, category, RULES)
    assert match_topic(title, tags, category, RECENT, RULES) is None


def test_combined_frc_ftc_thread_kept():
    title = "FRC 12062 Bulldog Bots & FTC 32539 LIC Bulldog Bots - 2026-2027 Build Thread"
    assert not is_excluded(title, [], "FIRST", RULES)
    assert match_topic(title, [], "FIRST", RECENT, RULES) == "build"


def test_ftc_inside_a_word_is_not_excluded():
    assert not is_excluded("Loftc 2027 Build Thread", [], None, RULES)


# --- BUILD topics must name a team -------------------------------------------

@pytest.mark.parametrize(
    "title, tags",
    [
        ('The "How to make an interesting 2027 build thread" thread', []),
        ("2027 Build Thread Tips and Tricks", ["build-blog"]),
        ("Open Alliance 2027 kickoff plans", ["openalliance", "2027"]),
    ],
)
def test_build_topics_without_a_team_dropped(title, tags):
    assert classify(title, tags, "General Forum", RULES) == "build"
    assert match_topic(title, tags, "General Forum", RECENT, RULES) is None


@pytest.mark.parametrize(
    "title, tags",
    [
        ("Quasics 2656 | 2027 Build Thread", []),
        ("FRC Team 342, The Burning Magnetos | 2027 Build Thread", []),
        ("Cyber Sailors 2027 Build Thread", ["frc8626"]),  # team only in the tag
    ],
)
def test_build_topics_with_a_team_kept(title, tags):
    assert match_topic(title, tags, "FRC Open Alliance", RECENT, RULES) == "build"


def test_ri3d_topics_do_not_need_a_team():
    assert match_topic("Ri3D at LSSU 2027 Build Thread", [], None, RECENT, RULES) == "ri3d"
    assert match_topic("AndyMark 2027 Showcase - Ri3D / Kitbot Scrimmage", [], None, RECENT, RULES) == "ri3d"


# --- skip rules -----------------------------------------------------------

def test_about_category_topic_skipped():
    title = "About the FRC Open Alliance category"
    assert should_skip(title, RULES)
    assert match_topic(title, [], "FRC Open Alliance", RECENT, RULES) is None


def test_normal_title_not_skipped():
    assert not should_skip("All about the 2027 build", RULES)


# --- team extraction ------------------------------------------------------

@pytest.mark.parametrize(
    "title, tags, team",
    [
        ("FRC Team 1710 | 2027 Build Thread | Open Alliance", [], "1710"),
        ("2102 Build Thread 2026-2027 Open Alliance", [], "2102"),
        ("FRC 3061 Huskie Robotics | 2026 Preseason Build Thread", [], "3061"),
        ("Spectrum 3847 | Build Blog 2026", [], "3847"),
        ("Ri3D at LSSU 2027 Build Thread", [], None),
        ("Robot in 3 Days 2027", [], None),
        ("Cyber Sailors 2027 Build Thread", [{"name": "frc8626"}], "8626"),
        ("9277 Sparkans | 2027 Build Thread", ["frc9999"], "9999"),  # tag wins
    ],
)
def test_extract_team(title, tags, team):
    assert extract_team(title, tags, RULES) == team
