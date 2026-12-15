"""Convert Slack mrkdwn to rich_text blocks and back (the drafts API only takes rich_text)."""

import re

_LIST_ITEM = re.compile(r"^\s*(?:([•\-*])|\d+[.)])\s+(.*)$")
_QUOTE = re.compile(r"^(?:>|&gt;) ?(.*)$")
_INLINE = re.compile(
    r"<(?P<link>(?:https?://|mailto:)[^|>\s]+)(?:\|(?P<label>[^>]+))?>"
    r"|<@(?P<user>[UW][A-Z0-9]+)(?:\|[^>]*)?>"
    r"|<#(?P<channel>C[A-Z0-9]+)(?:\|[^>]*)?>"
    r"|<!(?P<broadcast>here|channel|everyone)(?:\|[^>]*)?>"
    r"|<!subteam\^(?P<usergroup>S[A-Z0-9]+)(?:\|[^>]*)?>"
    r"|`(?P<code>[^`\n]+)`"
    r"|(?<![\w*])\*(?!\s)(?P<bold>[^*\n]+?)(?<!\s)\*(?![\w*])"
    r"|(?<![\w_])_(?!\s)(?P<italic>[^_\n]+?)(?<!\s)_(?![\w_])"
    r"|(?<![\w~])~(?!\s)(?P<strike>[^~\n]+?)(?<!\s)~(?![\w~])"
    r"|(?P<url>https?://[^\s<>]*[^\s<>.,;:!?)\]'\"])"
    r"|:(?P<emoji>[a-z0-9_+\-]*[a-z][a-z0-9_+\-]*):(?!//)"
)
_MARKS = {"bold": "*", "italic": "_", "strike": "~"}


def _unescape(s):
    """Undo mrkdwn entity escapes; rich_text text is literal."""
    return s.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def _inline(text):
    """Parse inline mrkdwn (styles, links, mentions, emoji) into rich_text elements."""
    out, pos = [], 0
    for m in _INLINE.finditer(text):
        if m.start() > pos:
            out.append({"type": "text", "text": _unescape(text[pos:m.start()])})
        pos = m.end()
        style = next((s for s in _MARKS if m[s]), None)
        if style:
            for el in _inline(m[style]):
                if el["type"] in ("text", "link"):
                    el.setdefault("style", {})[style] = True
                out.append(el)
        elif m["link"]:
            out.append({"type": "link", "url": m["link"], **({"text": _unescape(m["label"])} if m["label"] else {})})
        elif m["user"]:
            out.append({"type": "user", "user_id": m["user"]})
        elif m["channel"]:
            out.append({"type": "channel", "channel_id": m["channel"]})
        elif m["broadcast"]:
            out.append({"type": "broadcast", "range": m["broadcast"]})
        elif m["usergroup"]:
            out.append({"type": "usergroup", "usergroup_id": m["usergroup"]})
        elif m["code"]:
            out.append({"type": "text", "text": _unescape(m["code"]), "style": {"code": True}})
        elif m["url"]:
            out.append({"type": "link", "url": m["url"]})
        else:
            out.append({"type": "emoji", "name": m["emoji"]})
    if pos < len(text):
        out.append({"type": "text", "text": _unescape(text[pos:])})
    return out


_BOX = re.compile(r"^:::(\+?)\s*(.*?)\s*$")


def to_blocks(text):
    """Convert mrkdwn to blocks: rich_text, a table block per markdown table, a collapsible container per :::Title ... ::: section (:::+Title starts open)."""
    blocks, buf, box, in_code = [], [], None, False

    def flush():
        blocks.extend(_segment(buf))
        buf.clear()

    def close(b):
        child = _segment(b["lines"])
        blocks.append({"type": "container", "title": {"type": "plain_text", "text": b["title"][:150]}, "is_collapsible": True,
                       "default_collapsed": not b["open"], "child_blocks": child or [_rich_text(" ")]})

    for line in text.strip("\n").split("\n"):
        m = None if in_code else _BOX.match(line)
        if in_code:
            in_code = not line.rstrip().endswith("```")
        elif line.lstrip().startswith("```"):
            in_code = not line.strip()[3:].endswith("```")
        if m and m[2]:
            if box:
                close(box)
            else:
                flush()
            box = {"title": m[2], "open": bool(m[1]), "lines": []}
            continue
        if m and box:
            close(box)
            box = None
            continue
        (box["lines"] if box else buf).append(line)
    if box:
        close(box)
    flush()
    return blocks or [_rich_text(text)]


def _is_row(line):
    s = line.strip()
    return len(s) >= 2 and s[0] == "|" and s[-1] == "|"


def _is_sep(line):
    return _is_row(line) and all(re.fullmatch(r"\s*:?-{3,}:?\s*", c) for c in line.strip()[1:-1].split("|"))


def _cells(row):
    """Split a markdown table row on | outside <...> links and not escaped as \\|."""
    cells, cur, depth, body = [], "", 0, row.strip()[1:-1]
    i = 0
    while i < len(body):
        ch = body[i]
        if ch == "\\" and body[i + 1:i + 2] == "|":
            cur += "|"
            i += 2
            continue
        depth += ch == "<"
        depth -= ch == ">" and depth > 0
        if ch == "|" and depth == 0:
            cells.append(cur.strip())
            cur = ""
        else:
            cur += ch
        i += 1
    return cells + [cur.strip()]


def _table(rows):
    """Markdown table rows (separator already dropped) -> Slack table block; formatted cells become rich_text, plain ones raw_text."""
    grid = [_cells(r) for r in rows]
    width = max(len(r) for r in grid)
    out = []
    for r in grid:
        row = []
        for text in r + [""] * (width - len(r)):
            els = _inline(text) if text else []
            if all(e["type"] == "text" and not e.get("style") for e in els):
                row.append({"type": "raw_text", "text": "".join(e["text"] for e in els) or " "})
            else:
                row.append({"type": "rich_text", "elements": [{"type": "rich_text_section", "elements": els}]})
        out.append(row)
    return {"type": "table", "rows": out}


def _segment(lines):
    """Blocks for a run of lines: rich_text, split around markdown tables (a | row followed by a |---| row)."""
    out, buf, i, in_code = [], [], 0, False

    def flush():
        if any(x.strip() for x in buf):
            out.append(_rich_text("\n".join(buf)))
        buf.clear()

    while i < len(lines):
        line = lines[i]
        if not in_code and _is_row(line) and i + 1 < len(lines) and _is_sep(lines[i + 1]):
            flush()
            rows, i = [line], i + 2
            while i < len(lines) and _is_row(lines[i]) and not _is_sep(lines[i]):
                rows.append(lines[i])
                i += 1
            out.append(_table(rows))
            continue
        if in_code:
            in_code = not line.rstrip().endswith("```")
        elif line.lstrip().startswith("```"):
            in_code = not line.strip()[3:].endswith("```")
        buf.append(line)
        i += 1
    flush()
    return out


def fallback_text(text):
    """Notification text for a message: ::: markers dropped, box titles kept."""
    return "\n".join(m[2] if m else line for line in text.split("\n") for m in [_BOX.match(line)] if not (m and not m[2]))


def _rich_text(text):
    """Convert mrkdwn to one rich_text block: sections, bullet/ordered lists, quotes, code blocks, --- dividers."""
    elements, buf, kind, code = [], [], None, None

    def flush(next_kind):
        """Emit buffered lines as one element; a section before a non-section ends with a newline, like Slack's composer."""
        if not buf:
            return
        if kind in ("bullet", "ordered"):
            items = [{"type": "rich_text_section", "elements": _inline(b)} for b in buf]
            elements.append({"type": "rich_text_list", "style": kind, "indent": 0, "border": 0, "elements": items})
        else:
            body = "\n".join(buf) + ("\n" if kind == "section" and next_kind in ("bullet", "ordered", "quote", "code", "divider") else "")
            if body:
                elements.append({"type": "rich_text_quote" if kind == "quote" else "rich_text_section", "elements": _inline(body)})
        buf.clear()

    def preformatted(lines):
        return {"type": "rich_text_preformatted", "border": 0, "elements": [{"type": "text", "text": "\n".join(lines).strip("\n")}]}

    for line in text.strip("\n").split("\n"):
        if code is not None:
            if line.rstrip().endswith("```"):
                code.append(line.rstrip()[:-3])
                elements.append(preformatted(code))
                code = None
            else:
                code.append(line)
            continue
        if line.strip() == "---":
            # same shape as the composer's Divider button
            flush("divider")
            kind = None
            elements.append({"type": "rich_text_divider", "fallback": None})
            continue
        if line.lstrip().startswith("```"):
            flush("code")
            kind, rest = None, line.strip()[3:]
            if rest.endswith("```"):
                elements.append(preformatted([rest[:-3]]))
            else:
                code = [rest]
            continue
        m, q = _LIST_ITEM.match(line), _QUOTE.match(line)
        line_kind = ("bullet" if m[1] else "ordered") if m else "quote" if q else "section"
        if line_kind != kind:
            flush(line_kind)
            kind = line_kind
        buf.append(m[2] if m else q[1] if q else line)
    if code is not None:
        elements.append(preformatted(code))
    flush(None)
    return {"type": "rich_text", "elements": elements}


def _render(elements):
    """Render inline rich_text elements to mrkdwn, wrapping same-style runs once."""
    out, active = [], set()
    for e in elements:
        style = {k for k, v in e.get("style", {}).items() if v and k in _MARKS}
        out += [_MARKS[k] for k in ("strike", "italic", "bold") if k in active - style]
        out += [_MARKS[k] for k in ("bold", "italic", "strike") if k in style - active]
        active = style
        t = e.get("type")
        if t == "link":
            s = f"<{e['url']}|{e['text']}>" if e.get("text") else e["url"]
        elif t == "user":
            s = f"<@{e['user_id']}>"
        elif t == "channel":
            s = f"<#{e['channel_id']}>"
        elif t == "emoji":
            s = f":{e['name']}:"
        elif t == "usergroup":
            s = f"<!subteam^{e['usergroup_id']}>"
        elif t == "broadcast":
            s = f"<!{e['range']}>"
        else:
            s = e.get("text", "")
        out.append(f"`{s}`" if e.get("style", {}).get("code") else s)
    out += [_MARKS[k] for k in ("strike", "italic", "bold") if k in active]
    return "".join(out)


def to_text(blocks):
    """Render rich_text blocks back to mrkdwn."""
    parts = []
    for block in blocks:
        for el in block.get("elements", []):
            t = el.get("type")
            if t == "rich_text_list":
                start = el.get("offset", 0)
                marks = [f"{start + i + 1}. " if el.get("style") == "ordered" else "• " for i in range(len(el.get("elements", [])))]
                body = "\n".join("  " * el.get("indent", 0) + mk + _render(s.get("elements", [])) for mk, s in zip(marks, el.get("elements", [])))
            elif t == "rich_text_quote":
                body = "\n".join("> " + ln for ln in _render(el.get("elements", [])).split("\n"))
            elif t == "rich_text_preformatted":
                body = "```\n" + _render(el.get("elements", [])) + "\n```"
            elif t == "rich_text_divider":
                body = "---"
            else:
                body = _render(el.get("elements", []))
            if parts and not parts[-1].endswith("\n"):
                parts.append("\n")
            parts.append(body)
    return "".join(parts)


def _obj_text(o):
    """Text of a Block Kit text object (mrkdwn/plain_text) or element."""
    if not isinstance(o, dict):
        return ""
    if o.get("type") == "image":
        return f"[image: {o.get('alt_text') or o.get('image_url', '')}]"
    if o.get("type") == "button":
        label = _obj_text(o.get("text"))
        return f"<{o['url']}|{label}>" if o.get("url") else f"[{label}]"
    if isinstance(o.get("text"), dict):
        return _obj_text(o["text"])
    return o.get("text", "")


def _cell(c):
    """One table cell as a single markdown-safe line."""
    if c.get("type") == "rich_text":
        s = to_text([c])
    else:
        s = str(c.get("text", c.get("value", c.get("number", ""))))
    return "".join(part if part.startswith("<") else part.replace("|", "\\|") for part in re.split(r"(<[^>]*>)", s.replace("\n", " "))).strip()


def blocks_to_text(blocks):
    """Render a message's blocks (rich_text, table, section, header, context, actions, image, ...) to mrkdwn, in order."""
    parts = []
    for b in blocks:
        t = b.get("type")
        if t == "rich_text":
            s = to_text([b])
        elif t == "table":
            rows = [[_cell(c) for c in row] for row in b.get("rows", [])]
            lines = ["| " + " | ".join(r) + " |" for r in rows]
            if lines:
                lines.insert(1, "|" + "---|" * len(rows[0]))
            s = "\n".join(lines)
        elif t == "header":
            s = f"*{_obj_text(b.get('text'))}*"
        elif t == "section":
            s = "\n".join(x for x in [_obj_text(b.get("text")), *(_obj_text(f) for f in b.get("fields", [])), _obj_text(b.get("accessory"))] if x)
        elif t in ("context", "actions"):
            s = " · ".join(x for x in (_obj_text(e) for e in b.get("elements", [])) if x)
        elif t == "image":
            s = _obj_text(b)
        elif t == "divider":
            s = "---"
        elif t == "markdown":
            s = b.get("text", "")
        elif t == "container":
            title = to_text([b["rich_text_title"]]) if b.get("rich_text_title") else _obj_text(b.get("title"))
            inner = blocks_to_text(b.get("child_blocks", []))
            if b.get("is_collapsible"):
                # same syntax to_blocks takes, so a read message can be edited and posted back
                s = f":::{'' if b.get('default_collapsed') else '+'}{title}\n{inner}\n:::"
            else:
                s = "\n".join(x for x in [f"*{title}*" if title else "", inner] if x)
        else:
            s = f"[{t} block]"
        if s:
            parts.append(s)
    return "\n".join(parts)
