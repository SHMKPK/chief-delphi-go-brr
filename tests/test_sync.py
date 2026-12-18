"""Offline tests for the sync loop and the Slack client, using fakes instead of the network."""

import json
from pathlib import Path

from cd_slack_mirror.config import load_config
from cd_slack_mirror.discourse import Discourse
from cd_slack_mirror.slack import Slack
from cd_slack_mirror.state import State
from cd_slack_mirror.sync import Syncer

ROOT = Path(__file__).resolve().parent.parent
BASE = "https://www.chiefdelphi.com"


def make_topic(topic_id=100, n_posts=5, title="FRC 1234 | 2027 Build Thread"):
    posts = [
        {"id": 1000 + i, "post_number": i, "post_type": 1, "name": f"User {i}",
         "username": f"user{i}", "created_at": "2026-11-01T00:00:00Z", "cooked": f"<p>post {i}</p>"}
        for i in range(1, n_posts + 1)
    ]
    topic = {
        "id": topic_id, "title": title, "slug": "frc-1234-2027-build-thread", "category_id": 89,
        "tags": [], "created_at": "2026-11-01T00:00:00Z", "last_posted_at": "2026-11-02T00:00:00Z",
        "posts_count": n_posts, "highest_post_number": n_posts,
        "post_stream": {"stream": [p["id"] for p in posts], "posts": posts[:2]},
    }
    return topic, {p["id"]: p for p in posts}


class FakeDiscourse(Discourse):
    def __init__(self, topic, all_posts):
        super().__init__(BASE, "test", min_interval=0, posts_batch_size=2)
        self._topic, self._posts = topic, all_posts

    def topic(self, topic_id):
        return self._topic

    def posts(self, topic_id, post_ids):
        self.request_count += 1
        return [self._posts[i] for i in post_ids]


class FakeSlack:
    def __init__(self):
        self.posted, self.updated = [], []

    def post_message(self, channel, text, thread_ts=None, images=()):
        self.posted.append((channel, text, thread_ts))
        self.images = getattr(self, "images", []) + [list(images)]
        return f"ts{len(self.posted)}"

    def update_message(self, channel, ts, text):
        self.updated.append((channel, ts, text))


def make_syncer(tmp_path, topic, posts, max_messages=300):
    cfg = load_config(ROOT / "config.yaml")
    state = State(tmp_path / "state.json")
    slack = FakeSlack()
    syncer = Syncer(cfg, FakeDiscourse(topic, posts), slack, state,
                    {"build": "CBUILD", "ri3d": "CRI3D"}, max_messages)
    syncer.category_names = {89: "FRC Open Alliance"}
    return syncer, slack, state


def test_backfill_posts_parent_then_every_post_oldest_first(tmp_path):
    topic, posts = make_topic(n_posts=5)
    syncer, slack, state = make_syncer(tmp_path, topic, posts)
    syncer.sync_topic(topic, "build")

    assert len(slack.posted) == 6
    assert slack.posted[0][2] is None  # parent
    assert all(p[2] == "ts1" and p[0] == "CBUILD" for p in slack.posted[1:])
    assert [f"post {i}" in slack.posted[i][1] for i in range(1, 6)] == [True] * 5
    assert len(slack.updated) == 1 and "*Posts:* 5" in slack.updated[0][2]
    saved = json.loads((tmp_path / "state.json").read_text())
    assert saved == {"100": {"channel": "CBUILD", "thread_ts": "ts1", "last_post_number": 5}}


def test_cap_spreads_backfill_across_runs(tmp_path):
    topic, posts = make_topic(n_posts=5)
    syncer, slack, state = make_syncer(tmp_path, topic, posts, max_messages=3)
    syncer.sync_topic(topic, "build")
    assert len(slack.posted) == 3  # parent + 2 replies
    assert state.get(100)["last_post_number"] == 2
    assert "mirrored through #2" in slack.updated[-1][2]

    # Next run resumes from the saved state without re-posting the parent.
    syncer2, slack2, _ = make_syncer(tmp_path, topic, posts, max_messages=300)
    syncer2.sync_topic(topic, "build")
    assert [p[2] for p in slack2.posted] == ["ts1", "ts1", "ts1"]
    assert ["post 3" in slack2.posted[0][1], "post 5" in slack2.posted[2][1]] == [True, True]
    assert syncer2.state.get(100)["last_post_number"] == 5


def test_no_new_posts_means_no_fetch_and_no_messages(tmp_path):
    topic, posts = make_topic(n_posts=5)
    syncer, slack, state = make_syncer(tmp_path, topic, posts)
    state.set(100, "CBUILD", "ts9", 5)
    syncer.dc.topic = lambda tid: (_ for _ in ()).throw(AssertionError("should not fetch"))
    syncer.sync_topic(topic, "build")
    assert slack.posted == [] and slack.updated == []


def test_small_action_posts_are_skipped_but_advance_state(tmp_path):
    topic, posts = make_topic(n_posts=3)
    posts[1003]["post_type"] = 3  # e.g. "This topic was automatically closed"
    syncer, slack, state = make_syncer(tmp_path, topic, posts)
    state.set(100, "CBUILD", "ts9", 1)
    syncer.sync_topic(topic, "build")
    assert len(slack.posted) == 1 and "post 2" in slack.posted[0][1]
    assert state.get(100)["last_post_number"] == 3


def test_existing_topic_keeps_its_channel(tmp_path):
    topic, posts = make_topic(n_posts=2)
    syncer, slack, state = make_syncer(tmp_path, topic, posts)
    state.set(100, "COLD", "ts9", 1)
    syncer.sync_topic(topic, "ri3d")
    assert slack.posted[0][0] == "COLD"


class FakeResponse:
    def __init__(self, status, body=None, headers=None):
        self.status_code, self._body, self.headers = status, body or {}, headers or {}

    def json(self):
        return self._body


def test_slack_retries_after_429(monkeypatch):
    slack = Slack("xoxb-test", min_interval=0)
    responses = [FakeResponse(429, headers={"Retry-After": "7"}),
                 FakeResponse(200, {"ok": True, "ts": "123.456"})]
    sleeps = []
    monkeypatch.setattr("cd_slack_mirror.slack.time.sleep", lambda s: sleeps.append(s))
    monkeypatch.setattr(slack.session, "post", lambda *a, **k: responses.pop(0))
    assert slack.post_message("C1", "hi", thread_ts="1.0") == "123.456"
    assert 7 in sleeps


def test_slack_fatal_error(monkeypatch):
    import pytest
    from cd_slack_mirror.slack import SlackError

    slack = Slack("xoxb-test", min_interval=0)
    monkeypatch.setattr(slack.session, "post",
                        lambda *a, **k: FakeResponse(200, {"ok": False, "error": "not_in_channel"}))
    with pytest.raises(SlackError) as exc:
        slack.post_message("C1", "hi")
    assert exc.value.fatal


# --- --topic and --recent ----------------------------------------------------

import pytest  # noqa: E402

from cd_slack_mirror.sync import ConfigError, parse_topic_ref  # noqa: E402


@pytest.mark.parametrize(
    "ref, topic_id",
    [
        ("526004", 526004),
        ("https://www.chiefdelphi.com/t/ri3d-at-lssu-2027-build-thread/526004", 526004),
        ("https://www.chiefdelphi.com/t/ri3d-at-lssu-2027-build-thread/526004/12", 526004),
        ("https://www.chiefdelphi.com/t/ri3d-at-lssu-2027-build-thread/526004?u=someone", 526004),
        ("https://www.chiefdelphi.com/t/526004", 526004),
        ("www.chiefdelphi.com/t/2102-build-thread/521559/", 521559),
    ],
)
def test_parse_topic_ref(ref, topic_id):
    assert parse_topic_ref(ref) == topic_id


def test_parse_topic_ref_rejects_other_links():
    with pytest.raises(ConfigError):
        parse_topic_ref("https://www.chiefdelphi.com/c/first/open-alliance/89")


def test_recent_posts_only_the_last_n_on_first_sight(tmp_path):
    topic, posts = make_topic(n_posts=5)
    syncer, slack, state = make_syncer(tmp_path, topic, posts)
    syncer.recent = 2
    syncer.sync_topic(topic, "build")
    assert len(slack.posted) == 3  # parent + posts 4 and 5
    assert ["post 4" in slack.posted[1][1], "post 5" in slack.posted[2][1]] == [True, True]
    assert state.get(100)["last_post_number"] == 5


def test_recent_zero_posts_only_the_parent_then_new_posts(tmp_path):
    topic, posts = make_topic(n_posts=5)
    syncer, slack, state = make_syncer(tmp_path, topic, posts)
    syncer.recent = 0
    syncer.sync_topic(topic, "build")
    assert len(slack.posted) == 1 and state.get(100)["last_post_number"] == 5

    # Someone posts #6 on Chief Delphi; the next run adds just that reply.
    topic6, posts6 = make_topic(n_posts=6)
    syncer2, slack2, _ = make_syncer(tmp_path, topic6, posts6)
    syncer2.sync_topic(topic6, "build")
    assert len(slack2.posted) == 1 and "post 6" in slack2.posted[0][1]
    assert slack2.posted[0][2] == "ts1"  # threaded under the original parent
    assert "*Posts:* 6" in slack2.updated[-1][2]


def test_only_topics_skips_discovery_and_rules(tmp_path):
    topic, posts = make_topic(n_posts=2, title="Swerve module question")  # matches no group
    syncer, slack, state = make_syncer(tmp_path, topic, posts)
    syncer.only_topics = [100]
    syncer.dc.categories = lambda: [{"id": 89, "name": "FRC Open Alliance"}]
    syncer.discover = lambda: (_ for _ in ()).throw(AssertionError("should not discover"))
    stats = syncer.run()
    assert stats.new_topics == 1 and len(slack.posted) == 3
    assert slack.posted[0][0] == "CBUILD"



# --- image blocks -------------------------------------------------------------

from cd_slack_mirror.mrkdwn import PostImage  # noqa: E402


def capture_posts(monkeypatch, slack, responses):
    sent = []
    monkeypatch.setattr("cd_slack_mirror.slack.time.sleep", lambda s: None)

    def fake_post(url, json=None, **kwargs):
        sent.append(json)
        return responses.pop(0)

    monkeypatch.setattr(slack.session, "post", fake_post)
    return sent


IMG_A = PostImage("https://cd.org/a_s.png", "https://cd.org/a.png", "arm")
IMG_B = PostImage("https://cd.org/b_s.png", "https://cd.org/b.png", "")
TEXT = "*Ada* · today\nBody text\n<https://cd.org/t/x/1/3|View post #3 on Chief Delphi>"


def test_images_sent_as_image_blocks(monkeypatch):
    slack = Slack("xoxb-test", min_interval=0)
    sent = capture_posts(monkeypatch, slack, [FakeResponse(200, {"ok": True, "ts": "1.1"})])
    assert slack.post_message("C1", TEXT, "9.9", images=[IMG_A, IMG_B]) == "1.1"
    blocks = sent[0]["blocks"]
    assert blocks[0] == {"type": "section", "text": {"type": "mrkdwn", "text": TEXT}}
    assert blocks[1] == {"type": "image", "image_url": "https://cd.org/a_s.png", "alt_text": "arm"}
    assert blocks[2]["image_url"] == "https://cd.org/b_s.png"
    assert blocks[2]["alt_text"] == "Image from the Chief Delphi post"
    assert sent[0]["text"] == TEXT and sent[0]["thread_ts"] == "9.9"


def test_no_images_means_plain_text_message(monkeypatch):
    slack = Slack("xoxb-test", min_interval=0)
    sent = capture_posts(monkeypatch, slack, [FakeResponse(200, {"ok": True, "ts": "1.1"})])
    slack.post_message("C1", TEXT)
    assert "blocks" not in sent[0]


def test_bad_image_is_dropped_and_linked(monkeypatch):
    slack = Slack("xoxb-test", min_interval=0)
    rejected = FakeResponse(200, {"ok": False, "error": "invalid_blocks", "response_metadata": {
        "messages": ["[ERROR] downloading image failed [json-pointer:/blocks/2/image_url]"]}})
    sent = capture_posts(monkeypatch, slack, [rejected, FakeResponse(200, {"ok": True, "ts": "2.2"})])
    assert slack.post_message("C1", TEXT, images=[IMG_A, IMG_B]) == "2.2"
    retry = sent[1]
    assert [b["image_url"] for b in retry["blocks"] if b["type"] == "image"] == ["https://cd.org/a_s.png"]
    assert retry["text"].splitlines()[-2:] == [
        "<https://cd.org/b.png|Image>", "<https://cd.org/t/x/1/3|View post #3 on Chief Delphi>"]


def test_unexplained_block_error_drops_all_images(monkeypatch):
    slack = Slack("xoxb-test", min_interval=0)
    rejected = FakeResponse(200, {"ok": False, "error": "invalid_blocks"})
    sent = capture_posts(monkeypatch, slack, [rejected, FakeResponse(200, {"ok": True, "ts": "3.3"})])
    assert slack.post_message("C1", TEXT, images=[IMG_A, IMG_B]) == "3.3"
    assert "blocks" not in sent[1]
    assert "<https://cd.org/a.png|Image>\n<https://cd.org/b.png|Image>" in sent[1]["text"]


def test_long_text_split_into_sections():
    from cd_slack_mirror.slack import SECTION_LIMIT, _sections

    text = "\n".join(["x" * 1000] * 7)
    sections = _sections(text)
    assert len(sections) > 1
    assert all(len(s["text"]["text"]) <= SECTION_LIMIT for s in sections)
    assert "\n".join(s["text"]["text"] for s in sections) == text


def test_sync_passes_images_through(tmp_path):
    topic, posts = make_topic(n_posts=1)
    posts[1001]["cooked"] = '<p>robot</p><img src="/uploads/r.jpg">'
    syncer, slack, state = make_syncer(tmp_path, topic, posts)
    syncer.sync_topic(topic, "build")
    assert slack.images[1] == [PostImage(f"{BASE}/uploads/r.jpg", f"{BASE}/uploads/r.jpg", "")]
