from cd_slack_mirror.formatting import parent_text, reply_message, slack_date, slack_datetime
from cd_slack_mirror.mrkdwn import PostImage, html_to_mrkdwn, post_images, truncate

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


def test_post_images_shows_resized_copy_and_links_original():
    html = (
        '<p><img class="emoji" src="/emoji.png"></p>'
        '<div class="lightbox-wrapper"><a class="lightbox" href="/uploads/original/a.png">'
        '<img src="/uploads/optimized/a_690.png" alt="intake"></a></div>'
        '<p><img src="https://example.com/b.png"></p>'
    )
    assert post_images(html, BASE) == [
        PostImage("https://www.chiefdelphi.com/uploads/optimized/a_690.png",
                  "https://www.chiefdelphi.com/uploads/original/a.png", "intake"),
        PostImage("https://example.com/b.png", "https://example.com/b.png", ""),
    ]
    assert html_to_mrkdwn(html, BASE) == ""


def test_post_images_skips_quotes_avatars_and_video_previews():
    html = (
        '<aside class="quote"><div class="title"><img class="avatar" src="/a.png"> bob:</div>'
        '<blockquote><p><img src="/quoted.png"></p></blockquote></aside>'
        '<div class="youtube-onebox lazy-video-container"><a class="video-thumbnail" href="https://youtu.be/x">'
        '<img class="youtube-thumbnail" src="https://i.ytimg.com/vi/x/hq.jpg"></a></div>'
        '<aside class="onebox"><img src="https://site.example/preview.png"></aside>'
    )
    assert post_images(html, BASE) == []


def test_post_images_protocol_relative_dedupe_and_none():
    html = '<img src="//cdn.example.com/c.jpg"><img src="//cdn.example.com/c.jpg">'
    assert [i.url for i in post_images(html, BASE)] == ["https://cdn.example.com/c.jpg"]
    assert post_images("<p>no pictures</p>", BASE) == []


def test_slack_can_show_image_types():
    assert PostImage("https://x.org/a.PNG", "").slack_can_show
    assert PostImage("https://x.org/a.jpeg?v=2", "").slack_can_show
    assert PostImage("https://x.org/render", "").slack_can_show  # no extension: let Slack try
    assert not PostImage("https://x.org/a.webp", "").slack_can_show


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


def _post(cooked, number=3):
    return {"name": "Ada T", "username": "cmdada", "created_at": "2026-11-09T00:13:34.104Z",
            "post_number": number, "cooked": cooked}


def test_reply_layout_with_image():
    cooked = ('<p>Day one done.</p><div class="lightbox-wrapper"><a class="lightbox" '
              'href="/uploads/x.png"><img src="/uploads/x_s.png"></a></div>')
    reply = reply_message(_post(cooked), 526004, "ri3d-at-lssu-2027-build-thread", BASE, 1500)
    assert reply.text == (
        "*Ada T* (@cmdada) · <!date^1794183214^{date_short_pretty} at {time}|2026-11-09 00:13 UTC>\n"
        "Day one done.\n"
        "<https://www.chiefdelphi.com/t/ri3d-at-lssu-2027-build-thread/526004/3|View post #3 on Chief Delphi>"
    )
    assert reply.images == [PostImage("https://www.chiefdelphi.com/uploads/x_s.png",
                                      "https://www.chiefdelphi.com/uploads/x.png", "")]


def test_reply_caps_images_and_notes_the_rest():
    cooked = "".join(f'<p><img src="/u/{i}.jpg"></p>' for i in range(7))
    reply = reply_message(_post(cooked), 1, "t", BASE, 1500, max_images=4)
    assert [i.url for i in reply.images] == [f"{BASE}/u/{i}.jpg" for i in range(4)]
    assert "_+3 more images on Chief Delphi_" in reply.text
    one_more = reply_message(_post(cooked), 1, "t", BASE, 1500, max_images=6)
    assert "_+1 more image on Chief Delphi_" in one_more.text


def test_reply_links_images_slack_cannot_show():
    reply = reply_message(_post('<p>hi</p><img src="/u/a.webp">'), 1, "t", BASE, 1500)
    assert reply.images == []
    assert f"<{BASE}/u/a.webp|Image>" in reply.text


def test_slack_dates_render_in_reader_time_zone_with_utc_fallback():
    assert slack_datetime("2026-11-09T00:13:34.104Z") == (
        "<!date^1794183214^{date_short_pretty} at {time}|2026-11-09 00:13 UTC>"
    )
    assert slack_date("2026-11-09T00:13:34.104Z") == "<!date^1794183214^{date_short}|2026-11-09>"


def test_parent_title_keeps_pipe_lookalike():
    topic = {
        "id": 526540, "slug": "9277-sparkans", "title": "9277 Sparkans | 2027 Build Thread | Open Alliance",
        "tags": [], "created_at": "2026-11-30T18:16:38Z", "last_posted_at": "2026-12-16T21:22:49Z",
        "posts_count": 7, "highest_post_number": 7,
    }
    first_line = parent_text(topic, BASE, "FRC Open Alliance", "9277").splitlines()[0]
    assert first_line == (
        "*<https://www.chiefdelphi.com/t/9277-sparkans/526540|"
        "9277 Sparkans \u01c0 2027 Build Thread \u01c0 Open Alliance>*"
    )
    assert first_line.count("|") == 1  # only the separator Slack expects


def test_body_link_label_with_pipe():
    html = '<p><a href="https://x.org/a">A | B</a></p>'
    assert html_to_mrkdwn(html, BASE) == "<https://x.org/a|A \u01c0 B>"
