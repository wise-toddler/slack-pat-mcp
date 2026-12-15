"""Checks mrkdwn <-> rich_text against the structure Slack's own composer produces."""

from slack_pat_mcp.richtext import blocks_to_text, fallback_text, to_blocks, to_text


def _rt(*elements):
    return [{"type": "rich_text", "elements": list(elements)}]


def _sec(*els):
    return {"type": "rich_text_section", "elements": list(els)}


def _t(text, **style):
    return {"type": "text", "text": text, **({"style": style} if style else {})}


def test_matches_native_composer():
    """Bold lead line + bullets + links, as the Slack composer stored it for a real message."""
    pr, issue = "https://github.com/emergentbase/xllm/pull/428", "https://github.com/emergentbase/xllm/issues/426"
    md = (f"*<{pr}|xllm#428>: stream idle timeout*\n• *Some Bedrock streams hang*\n• PR adds a `300s` wait\n"
          f"• Open question: each\n<{pr}|PR #428> · <{issue}|issue #426>")
    native = _rt(
        _sec({"type": "link", "url": pr, "text": "xllm#428", "style": {"bold": True}}, _t(": stream idle timeout", bold=True), _t("\n")),
        {"type": "rich_text_list", "style": "bullet", "indent": 0, "border": 0, "elements": [
            _sec(_t("Some Bedrock streams hang", bold=True)),
            _sec(_t("PR adds a "), _t("300s", code=True), _t(" wait")),
            _sec(_t("Open question: each")),
        ]},
        _sec({"type": "link", "url": pr, "text": "PR #428"}, _t(" · "), {"type": "link", "url": issue, "text": "issue #426"}),
    )
    assert to_blocks(md) == native
    assert to_text(native) == md


def test_peer_repro():
    """The reported bug: *a* then a bullet."""
    assert to_blocks("*a*\n• b") == _rt(_sec(_t("a", bold=True), _t("\n")), {"type": "rich_text_list", "style": "bullet", "indent": 0, "border": 0, "elements": [_sec(_t("b"))]})


def test_ordered_quote_code_roundtrip():
    md = "1. one\n2. two\n> quoted *bold*\n```\nx = 1\n\ny = 2\n```\nafter"
    blocks = to_blocks(md)
    kinds = [e["type"] for e in blocks[0]["elements"]]
    assert kinds == ["rich_text_list", "rich_text_quote", "rich_text_preformatted", "rich_text_section"], kinds
    assert blocks[0]["elements"][0]["style"] == "ordered"
    assert blocks[0]["elements"][2]["elements"][0]["text"] == "x = 1\n\ny = 2"
    assert to_text(blocks) == md


def test_inline_edge_cases():
    """snake_case, URLs with underscores, times and label:url must stay literal/links, not styles/emoji."""
    assert to_blocks("use my_var at 10:30:45 see https://x.com/a_b_c.")[0]["elements"][0]["elements"] == [
        _t("use my_var at 10:30:45 see "), {"type": "link", "url": "https://x.com/a_b_c"}, _t(".")]
    assert to_blocks("Link:https://x.com")[0]["elements"][0]["elements"] == [_t("Link:"), {"type": "link", "url": "https://x.com"}]
    assert to_blocks("hey <@U0ALM4FNFJ7> :tada: a &lt; b")[0]["elements"][0]["elements"] == [
        _t("hey "), {"type": "user", "user_id": "U0ALM4FNFJ7"}, _t(" "), {"type": "emoji", "name": "tada"}, _t(" a < b")]
    assert to_text(to_blocks("plain line\nsecond line")) == "plain line\nsecond line"


def test_broadcast_usergroup_mailto():
    """Common message markup that must survive now that posts go through to_blocks."""
    assert to_blocks("<!here> ping <!subteam^S0123ABC|@oncall> or <mailto:a@b.co|mail>")[0]["elements"][0]["elements"] == [
        {"type": "broadcast", "range": "here"}, _t(" ping "), {"type": "usergroup", "usergroup_id": "S0123ABC"},
        _t(" or "), {"type": "link", "url": "mailto:a@b.co", "text": "mail"}]


def test_blocks_to_text_table_and_bot_blocks():
    """Tables and bot blocks used to vanish: messages only kept text, which Slack fills with a fallback."""
    head = lambda t: {"type": "rich_text", "elements": [_sec(_t(t, bold=True))]}
    blocks = [
        {"type": "rich_text", "elements": [_sec({"type": "user", "user_id": "U1"}, _t(", see this"))]},
        {"type": "table", "rows": [[head("Fix"), head("PRs")],
                                   [{"type": "raw_text", "text": "a | b\nc"}, {"type": "raw_text", "text": "#1"}],
                                   [{"type": "raw_text", "text": "d"}, {"type": "raw_number", "text": "42"}]]},
        {"type": "header", "text": {"type": "plain_text", "text": "Incident"}},
        {"type": "section", "text": {"type": "mrkdwn", "text": "*Status* resolved"}, "fields": [{"type": "mrkdwn", "text": "Sev 2"}],
         "accessory": {"type": "button", "text": {"type": "plain_text", "text": "Open"}, "url": "https://x.co/i"}},
        {"type": "context", "elements": [{"type": "mrkdwn", "text": "*Sent using* <@U2>"}, {"type": "image", "alt_text": "logo", "image_url": "https://x.co/l.png"}]},
        {"type": "actions", "elements": [{"type": "button", "text": {"type": "plain_text", "text": "Reopen"}}, {"type": "button", "text": {"type": "plain_text", "text": "Review"}}]},
        {"type": "divider"},
        {"type": "video", "title": {"type": "plain_text", "text": "v"}},
    ]
    assert blocks_to_text(blocks) == (
        "<@U1>, see this\n"
        "| *Fix* | *PRs* |\n|---|---|\n| a \\| b c | #1 |\n| d | 42 |\n"
        "*Incident*\n"
        "*Status* resolved\nSev 2\n<https://x.co/i|Open>\n"
        "*Sent using* <@U2> · [image: logo]\n"
        "[Reopen] · [Review]\n"
        "---\n"
        "[video block]"), blocks_to_text(blocks)


def test_divider_matches_native_composer():
    """Shape copied from a message written with the composer's Divider button."""
    native = _rt(_sec(_t("hi there\n")), {"type": "rich_text_divider", "fallback": None}, _sec(_t("here is my msg")))
    assert to_blocks("hi there\n---\nhere is my msg") == native
    assert to_text(native) == "hi there\n---\nhere is my msg"
    assert to_blocks("x\n|---|")[0]["elements"] == [_sec(_t("x\n|---|"))]


def test_container_block_renders_title_and_children():
    """Collapsible containers (is_collapsible) hide their content behind a title in Slack; reads should still see it."""
    c = {"type": "container", "title": {"type": "plain_text", "text": "Details"}, "is_collapsible": True,
         "child_blocks": [{"type": "section", "text": {"type": "mrkdwn", "text": "hidden part"}}, {"type": "divider"}]}
    assert blocks_to_text([c]) == ":::+Details\nhidden part\n---\n:::"
    assert blocks_to_text([dict(c, is_collapsible=False)]) == "*Details*\nhidden part\n---"


def test_collapsible_box_syntax():
    """:::Title ... ::: becomes a collapsed container, matching what Slack rendered as a click-to-expand box."""
    text = "intro\n:::Details\n• one\n• two\n:::\n:::+Notes\nopen one\n:::\noutro"
    b = to_blocks(text)
    assert [x["type"] for x in b] == ["rich_text", "container", "container", "rich_text"], b
    assert b[1]["title"]["text"] == "Details" and b[1]["is_collapsible"] and b[1]["default_collapsed"] is True
    assert b[1]["child_blocks"][0]["elements"][0]["type"] == "rich_text_list"
    assert b[2]["default_collapsed"] is False
    assert blocks_to_text(b) == text
    assert fallback_text(text) == "intro\nDetails\n• one\n• two\nNotes\nopen one\noutro"
    assert [x["type"] for x in to_blocks("```\n:::Not a box\n:::\n```")] == ["rich_text"]
    assert [x["type"] for x in to_blocks("a\n:::\nb")] == ["rich_text"]
    assert [x["type"] for x in to_blocks(":::Open to the end\nx")] == ["container"]


def test_markdown_table_becomes_native_table():
    """Shape the composer stores for a table (bold rich_text header cells, raw_text body cells); edits used to flatten it to text."""
    head = lambda t: {"type": "rich_text", "elements": [_sec(_t(t, bold=True))]}
    raw = lambda t: {"type": "raw_text", "text": t}
    text = "see\n| *Fix* | *Merged PRs* |\n|---|---|\n| Video notifications | Cortex #152 |\n| a \\| b | <https://x.co|#1> |"
    b = to_blocks(text)
    assert [x["type"] for x in b] == ["rich_text", "table"], b
    assert b[1]["rows"][:2] == [[head("Fix"), head("Merged PRs")], [raw("Video notifications"), raw("Cortex #152")]]
    assert b[1]["rows"][2] == [raw("a | b"), {"type": "rich_text", "elements": [_sec({"type": "link", "url": "https://x.co", "text": "#1"})]}]
    assert blocks_to_text(b) == text
    boxed = ":::Results\n| a | b |\n|---|---|\n| 1 |\n:::"
    inner = to_blocks(boxed)[0]["child_blocks"][0]
    assert inner["type"] == "table" and inner["rows"][1] == [raw("1"), raw(" ")], inner
    assert [x["type"] for x in to_blocks("```\n| a |\n|---|\n```")] == ["rich_text"]
    assert [x["type"] for x in to_blocks("| not | a table |\nno separator")] == ["rich_text"]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
