from cd_slack_mirror.formatting import reply_text
from cd_slack_mirror.mrkdwn import first_image_url, html_to_mrkdwn, truncate

BASE = "https://www.chiefdelphi.com"


def test_inline_formatting_and_links():
    html = '<p>We <strong>finished</strong> the <em>intake</em>. See <a href="/t/foo/1">this</a> &amp; <a href="https://x.org">https://x.org</a></p>'
    assert html_to_mrkdwn(html, BASE) == (
        "We *finished* the _intake_. See <https://www.chiefdelphi.com/t/foo/1|this> &amp; <https://x.org>"
    )


def test_escapes_angle_brackets():
    assert html_to_mrkdwn("<p>a &lt; b &gt; c</p>", BASE) == "a &lt; b &gt; c"


def test_lists_and_paragraphs():
    html = "<p>Plan:</p><ul><li>Drive</li><li>Arm</li></ul><ol><li>One</li><li>Two</li></ol>"
    assert html_to_mrkdwn(html, BASE) == "Plan:\n\n• Drive\n• Arm\n\n1. One\n2. Two"


def test_code_block_keeps_indentation():
    html = "<pre><code>if x:\n    go()\n</code></pre>"
    assert html_to_mrkdwn(html, BASE) == "```\nif x:\n    go()\n```"


def test_discourse_quote():
    html = (
        '<aside class="quote"><div class="title"><img class="avatar" src="/a.png"> alice:</div>'
        "<blockquote><p>Nice robot</p></blockquote></aside><p>Thanks!</p>"
    )
    assert html_to_mrkdwn(html, BASE) == "> _alice wrote:_\n> Nice robot\n\nThanks!"


def test_emoji_and_mentions():
    html = '<p>Go <a class="mention" href="/u/bob">@bob</a> <img class="emoji" alt=":tada:" src="/e.png"></p>'
    assert html_to_mrkdwn(html, BASE) == "Go @bob :tada:"


def test_first_image_prefers_lightbox_original():
    html = (
        '<p><img class="emoji" src="/emoji.png"></p>'
        '<div class="lightbox-wrapper"><a class="lightbox" href="/uploads/original/a.png">'
        '<img src="/uploads/optimized/a_690.png"></a></div>'
        '<p><img src="https://example.com/b.png"></p>'
    )
    assert first_image_url(html, BASE) == "https://www.chiefdelphi.com/uploads/original/a.png"
    assert html_to_mrkdwn(html, BASE) == ""


def test_first_image_protocol_relative_and_none():
    assert first_image_url('<img src="//cdn.example.com/c.jpg">', BASE) == "https://cdn.example.com/c.jpg"
    assert first_image_url("<p>no pictures</p>", BASE) is None


def test_truncate_short_text_unchanged():
    assert truncate("hello", 10) == "hello"


def test_truncate_on_word_boundary():
    text = "word " * 400
    out = truncate(text, 1500)
    assert len(out) <= 1502
    assert out.endswith("word …")


def test_truncate_never_splits_a_link():
    text = "a" * 1490 + " <https://www.chiefdelphi.com/t/some-long-topic/1|link text>"
    out = truncate(text, 1500)
    assert "<https" not in out
    assert out.endswith(" …")


def test_truncate_closes_code_block():
    out = truncate("```\n" + "x = 1\n" * 400, 1500)
    assert out.count("```") == 2


def test_reply_text_layout():
    post = {
        "name": "Ada T",
        "username": "cmdada",
        "created_at": "2026-11-09T00:13:34.104Z",
        "post_number": 3,
        "cooked": '<p>Day one done.</p><div class="lightbox-wrapper"><a class="lightbox" href="/uploads/x.png"><img src="/uploads/x_s.png"></a></div>',
    }
    assert reply_text(post, 526004, "ri3d-at-lssu-2027-build-thread", BASE, 1500) == (
        "*Ada T* (@cmdada) · 2026-11-09 00:13 UTC\n"
        "Day one done.\n"
        "https://www.chiefdelphi.com/uploads/x.png\n"
        "<https://www.chiefdelphi.com/t/ri3d-at-lssu-2027-build-thread/526004/3|View post #3 on Chief Delphi>"
    )
