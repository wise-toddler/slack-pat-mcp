"""Slack PAT MCP Server."""
import json
import re
import sys
from . import api
from .canvas import html_to_markdown
from .richtext import blocks_to_text

_user_cache = {}

TOOLS = [
    {
        "name": "slack_channel",
        "description": "Manage Slack conversations. Actions: list, list_dms, history, thread, open_dm. Messages with tables, buttons or other blocks have them rendered into text; raw=true returns Slack's untouched message JSON",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "list_dms", "history", "thread", "open_dm"]},
                "types": {"type": "string", "default": "public_channel,private_channel", "description": "Channel types (for list)"},
                "channel": {"type": "string", "description": "Channel ID (for history/thread)"},
                "thread_ts": {"type": "string", "description": "Parent message timestamp (for thread)"},
                "raw": {"type": "boolean", "default": False, "description": "Return Slack's untouched messages (for history/thread)"},
                "users": {"type": "string", "description": "Comma-separated user IDs (for open_dm)"},
                "oldest": {"type": "string", "description": "Only messages after this ts (for history/thread; thread always includes the parent)"},
                "latest": {"type": "string", "description": "Only messages before this ts (for history/thread)"},
                "cursor": {"type": "string", "description": "Pagination cursor"},
                "limit": {"type": "integer", "default": 20, "description": "Results per page"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "slack_chat",
        "description": "Send, edit, delete messages and react. Actions: post, update, delete, react_add, react_remove. text is Slack mrkdwn; a line of only --- is a divider; :::Title ... ::: wraps lines in a collapsed box readers click to open (:::+Title starts open); a markdown table (| a | b | then |---|---|) becomes a Slack table. To READ threads use slack_channel action=thread. To save without sending use slack_drafts",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["post", "update", "delete", "react_add", "react_remove"]},
                "channel": {"type": "string", "description": "Channel ID"},
                "text": {"type": "string", "description": "Message text (for post/update)"},
                "ts": {"type": "string", "description": "Message timestamp (for update/delete/react)"},
                "thread_ts": {"type": "string", "description": "Reply to thread (for post)"},
                "emoji": {"type": "string", "description": "Emoji name without colons, or a comma-separated list to add/remove several (for react; Slack caps ~23 reactions per person per message)"},
            },
            "required": ["action", "channel"]
        }
    },
    {
        "name": "slack_search",
        "description": "Search messages. Supports Slack syntax: from:user in:channel has:emoji before:date after:date",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query"},
                "sort": {"type": "string", "default": "timestamp", "enum": ["timestamp", "score"]},
                "count": {"type": "integer", "default": 20},
                "cursor": {"type": "string", "description": "Pagination cursor"},
            },
            "required": ["query"]
        }
    },
    {
        "name": "slack_files",
        "description": "File operations. Actions: list, info, upload, delete, download. upload posts text as a file, or as a code/text snippet with snippet_type (optionally in a thread, with a message). download saves a file (e.g. one attached to a message) locally and returns its path; text files also return content",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "info", "upload", "delete", "download"]},
                "channel": {"type": "string", "description": "Channel ID (for list/upload)"},
                "file_id": {"type": "string", "description": "File ID F... (for info/delete/download)"},
                "dest_dir": {"type": "string", "description": "Directory to save into (for download; default: system temp dir/slack-pat-mcp)"},
                "content": {"type": "string", "description": "Text content to upload (for upload)"},
                "filename": {"type": "string", "default": "file.txt", "description": "Filename (for upload)"},
                "title": {"type": "string", "description": "File title (for upload)"},
                "snippet_type": {"type": "string", "description": "Make the upload a text snippet with this syntax, e.g. text, python, javascript, json, shell (for upload)"},
                "thread_ts": {"type": "string", "description": "Post the upload as a reply in this thread; needs channel (for upload)"},
                "initial_comment": {"type": "string", "description": "Message posted with the upload (for upload)"},
                "cursor": {"type": "string", "description": "Pagination cursor"},
                "limit": {"type": "integer", "default": 20},
            },
            "required": ["action"]
        }
    },
    {
        "name": "slack_users",
        "description": "User operations. Actions: list, info, profile, usergroups",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "info", "profile", "usergroups", "set_status"]},
                "user_id": {"type": "string", "description": "User ID (for info/profile)"},
                "status_text": {"type": "string", "description": "Status message (for set_status)"},
                "status_emoji": {"type": "string", "description": "Status emoji e.g. :coffee: (for set_status)"},
                "status_expiration": {"type": "integer", "default": 0, "description": "Unix timestamp when status expires, 0=no expiry (for set_status)"},
                "cursor": {"type": "string", "description": "Pagination cursor"},
                "limit": {"type": "integer", "default": 100},
            },
            "required": ["action"]
        }
    },
    {
        "name": "slack_drafts",
        "description": "Drafts saved in your Slack Drafts (not sent). Actions: create, list, update, delete, send (posts the draft exactly as stored to its channel/thread, then deletes it; only when the user says to send). text is Slack mrkdwn like slack_chat post: *bold* _italic_ ~strike~ `code`, ```code blocks```, > quotes, lines starting with •/-/* or 1. become lists, <url|label>, <@U...>, :emoji:, a line of only --- is a divider, :::Title ... ::: a collapsed box, a markdown table a Slack table. One draft per channel/thread (self-DM allows many): on attached_draft_exists, list and update the existing one",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["create", "list", "update", "delete", "send"]},
                "channel": {"type": "string", "description": "Channel/DM ID C.../D.../G... (for create)"},
                "text": {"type": "string", "description": "Draft text in Slack mrkdwn (for create/update)"},
                "thread_ts": {"type": "string", "description": "Draft a thread reply (for create)"},
                "draft_id": {"type": "string", "description": "Draft ID Dr... (for update/delete/send)"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "slack_canvas",
        "description": "Slack canvases. Actions: read, create, edit, lookup, delete. read returns the canvas as markdown (with_sections=true adds section ids for edit) and works on the browser session. create/edit/lookup/delete use Slack's canvas API, which needs a valid xoxp PAT with canvases:read/canvases:write. Markdown is standard: # headings, **bold**, - lists, [text](url)",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["read", "create", "edit", "lookup", "delete"]},
                "canvas_id": {"type": "string", "description": "Canvas file ID F... (for read/edit/lookup/delete)"},
                "with_sections": {"type": "boolean", "default": False, "description": "Also return [{id, type, text}] per block (for read)"},
                "title": {"type": "string", "description": "Canvas title (for create)"},
                "channel": {"type": "string", "description": "Channel ID to tab the new canvas in (for create)"},
                "markdown": {"type": "string", "description": "Content (for create/edit)"},
                "operation": {"type": "string", "enum": ["insert_at_end", "insert_at_start", "insert_after", "insert_before", "replace", "delete"], "description": "Edit operation; insert_after/insert_before/delete and section replace need section_id (for edit)"},
                "section_id": {"type": "string", "description": "Section id temp:C:... from read with_sections or lookup (for edit)"},
                "contains_text": {"type": "string", "description": "Find sections containing this text (for lookup)"},
                "section_types": {"type": "string", "description": "Comma-separated: h1,h2,h3,any_header (for lookup)"},
            },
            "required": ["action"]
        }
    },
]


def _condense_channel(ch):
    return {
        "id": ch.get("id"),
        "name": ch.get("name", ch.get("id")),
        "type": "im" if ch.get("is_im") else "mpim" if ch.get("is_mpim") else "channel",
        "is_member": ch.get("is_member", False),
        "num_members": ch.get("num_members", 0),
    }


def _resolve_mentions(text):
    """Replace <@U...> with <@U...> (display_name)."""
    if not text:
        return text
    _ensure_user_cache()
    return re.sub(r"<@(U[A-Z0-9]+)>", lambda m: f"<@{m.group(1)}> ({_user_cache.get(m.group(1), m.group(1))})", text)


def _condense_attachment(a):
    fields = {"title": a.get("title"), "text": blocks_to_text(a["blocks"]) if a.get("blocks") else a.get("text") or a.get("fallback"), "url": a.get("title_link") or a.get("from_url"), "service": a.get("service_name")}
    return {k: v for k, v in fields.items() if v}


def _message_text(msg):
    """Message rendered from its blocks when it has any, else Slack's text."""
    # text is only a fallback: it drops tables/buttons, `code` and dividers, and chat.update leaves it escaped or flattened
    blocks = msg.get("blocks") or []
    return blocks_to_text(blocks) if blocks else msg.get("text")


def _condense_message(msg):
    m = {
        "ts": msg.get("ts"),
        "user": msg.get("user"),
        "text": _resolve_mentions(_message_text(msg)),
        "reactions": msg.get("reactions"),
        "reply_count": msg.get("reply_count"),
        "thread_ts": msg.get("thread_ts"),
    }
    if msg.get("files"):
        m["files"] = [_condense_file(f) for f in msg["files"]]
    if msg.get("attachments"):
        m["attachments"] = [_condense_attachment(a) for a in msg["attachments"]]
    return m


def _condense_draft(d):
    dest = (d.get("destinations") or [{}])[0]
    return {"id": d.get("id"), "channel": dest.get("channel_id"), "thread_ts": dest.get("thread_ts"), "text": blocks_to_text(d.get("blocks", []))}


def _condense_file(f):
    return {
        "id": f.get("id"),
        "name": f.get("name"),
        "title": f.get("title"),
        "filetype": f.get("filetype"),
        "mimetype": f.get("mimetype"),
        "size": f.get("size"),
        "user": f.get("user"),
        "channels": f.get("channels", []),
        "url_private": f.get("url_private"),
        "created": f.get("created"),
    }


def _condense_user(u):
    p = u.get("profile", {})
    return {
        "id": u.get("id"),
        "name": u.get("name"),
        "real_name": u.get("real_name", p.get("real_name", "")),
        "display_name": p.get("display_name", ""),
        "email": p.get("email", ""),
    }


def _ensure_user_cache():
    global _user_cache
    if _user_cache:
        return
    cursor = ""
    while True:
        result = api.users_list(cursor, limit=200)
        for u in result.get("members", []):
            p = u.get("profile", {})
            _user_cache[u["id"]] = p.get("display_name") or u.get("real_name") or u.get("name", "")
        cursor = result.get("response_metadata", {}).get("next_cursor", "")
        if not cursor:
            break


def _paginated(data, key):
    items = data.get(key, [])
    cursor = data.get("response_metadata", {}).get("next_cursor", "")
    return {key: items, "next_cursor": cursor}


def handle_channel(args):
    action = args["action"]
    if action == "list":
        data = api.conversations_list(args.get("types", "public_channel,private_channel"), args.get("cursor", ""), args.get("limit", 100))
        r = _paginated(data, "channels")
        r["channels"] = [_condense_channel(ch) for ch in r["channels"]]
        return r
    if action == "list_dms":
        data = api.conversations_list("im,mpim", args.get("cursor", ""), args.get("limit", 50))
        _ensure_user_cache()
        dms = [{"channel_id": ch.get("id"), "user_id": ch.get("user", ""), "user_name": _user_cache.get(ch.get("user", ""), ch.get("user", ""))} for ch in data.get("channels", [])]
        return {"dms": dms, "next_cursor": data.get("response_metadata", {}).get("next_cursor", "")}
    if action == "history":
        data = api.conversations_history(args["channel"], args.get("cursor", ""), args.get("limit", 20), args.get("oldest", ""), args.get("latest", ""))
        r = _paginated(data, "messages")
        if not args.get("raw"):
            r["messages"] = [_condense_message(m) for m in r["messages"]]
        return r
    if action == "thread":
        data = api.conversations_replies(args["channel"], args["thread_ts"], args.get("cursor", ""), args.get("limit", 50), args.get("oldest", ""), args.get("latest", ""))
        r = _paginated(data, "messages")
        if not r["messages"]:
            # Slack always returns the parent, even with oldest, so an empty list means a failed read
            raise RuntimeError("Slack returned no messages for this thread (it always includes the parent): treat as a failed read and retry")
        if not args.get("raw"):
            r["messages"] = [_condense_message(m) for m in r["messages"]]
        return r
    if action == "open_dm":
        return api.conversations_open(args["users"])
    return {"error": f"Unknown action: {action}. Valid: list, list_dms, history, thread, open_dm"}


def handle_chat(args):
    action = args["action"]
    if action == "post":
        return api.chat_post(args["channel"], args["text"], args.get("thread_ts", ""))
    if action == "update":
        return api.chat_update(args["channel"], args["ts"], args["text"])
    if action == "delete":
        api.chat_delete(args["channel"], args["ts"])
        return {"success": True}
    if action in ("react_add", "react_remove"):
        fn = api.reactions_add if action == "react_add" else api.reactions_remove
        names = [e.strip().strip(":") for e in str(args["emoji"]).split(",") if e.strip().strip(":")]
        if len(names) == 1:
            fn(args["channel"], args["ts"], names[0])
            return {"success": True}
        results = {}
        for name in names:
            try:
                fn(args["channel"], args["ts"], name)
                results[name] = "ok"
            except Exception as e:
                results[name] = str(e)
        return {"success": all(v == "ok" for v in results.values()), "results": results}
    return {"error": f"Unknown action: {action}. Valid: post, update, delete, react_add, react_remove. To read threads use slack_channel action=thread"}


def handle_files(args):
    action = args["action"]
    if action == "list":
        data = api.files_list(args.get("channel", ""), args.get("cursor", ""), args.get("limit", 20))
        files = [_condense_file(f) for f in data.get("files", [])]
        paging = data.get("paging", {})
        return {"files": files, "paging": paging}
    if action == "info":
        return _condense_file(api.files_info(args["file_id"]).get("file", {}))
    if action == "upload":
        return api.files_upload(args.get("channel", ""), args["content"], args.get("filename", "file.txt"), args.get("title", ""),
                                args.get("snippet_type", ""), args.get("thread_ts", ""), args.get("initial_comment", ""))
    if action == "delete":
        api.files_delete(args["file_id"])
        return {"success": True}
    if action == "download":
        return api.files_download(args["file_id"], args.get("dest_dir", ""))
    return {"error": f"Unknown action: {action}. Valid: list, info, upload, delete, download"}


def handle_users(args):
    action = args["action"]
    if action == "list":
        data = api.users_list(args.get("cursor", ""), args.get("limit", 100))
        r = _paginated(data, "members")
        r["members"] = [_condense_user(u) for u in r["members"]]
        return r
    if action == "info":
        return _condense_user(api.users_info(args["user_id"]).get("user", {}))
    if action == "profile":
        return api.users_profile(args["user_id"])
    if action == "usergroups":
        return api.usergroups_list()
    if action == "set_status":
        profile = {
            "status_text": args.get("status_text", ""),
            "status_emoji": args.get("status_emoji", ""),
            "status_expiration": args.get("status_expiration", 0),
        }
        return api.users_profile_set(profile)
    return {"error": f"Unknown action: {action}. Valid: list, info, profile, usergroups, set_status"}


def handle_canvas(args):
    action = args["action"]
    if action == "read":
        f, html = api.canvas_html(args["canvas_id"])
        markdown, sections = html_to_markdown(html)
        r = {"id": f.get("id"), "title": f.get("title"), "markdown": markdown}
        if args.get("with_sections"):
            r["sections"] = sections
        return r
    if action == "create":
        return api.canvases_create(args.get("title", ""), args.get("markdown", ""), args.get("channel", ""))
    if action == "edit":
        api.canvases_edit(args["canvas_id"], args["operation"], args.get("markdown", ""), args.get("section_id", ""))
        return {"success": True}
    if action == "lookup":
        return api.canvases_sections_lookup(args["canvas_id"], args.get("contains_text", ""), args.get("section_types", ""))
    if action == "delete":
        api.canvases_delete(args["canvas_id"])
        return {"success": True}
    return {"error": f"Unknown action: {action}. Valid: read, create, edit, lookup, delete"}


def handle_drafts(args):
    action = args["action"]
    if action == "create":
        return _condense_draft(api.drafts_create(args["channel"], args["text"], args.get("thread_ts", ""))["draft"])
    if action == "list":
        data = api.drafts_list()
        r = {"drafts": [_condense_draft(d) for d in data.get("drafts", []) if not d.get("is_deleted") and not d.get("is_sent")]}
        if data.get("has_more"):
            r["note"] = "Slack returned only the newest drafts and offers no paging"
        return r
    if action == "update":
        return _condense_draft(api.drafts_update(args["draft_id"], args["text"])["draft"])
    if action == "delete":
        api.drafts_delete(args["draft_id"])
        return {"success": True}
    if action == "send":
        return api.drafts_send(args["draft_id"])
    return {"error": f"Unknown action: {action}. Valid: create, list, update, delete, send"}


_TS_ARGS = ("ts", "thread_ts", "oldest", "latest")
_TEXT_ARGS = ("text", "markdown", "content", "query", "status_text", "initial_comment", "title", "contains_text")


def _normalize_args(args):
    """CLI callers JSON-parse values, turning ts into floats (drops trailing zeros; drafts reject numbers) and digit-only text into ints."""
    args = dict(args)
    for k in _TS_ARGS:
        if isinstance(args.get(k), (int, float)) and not isinstance(args[k], bool):
            args[k] = f"{args[k]:.6f}"
    for k in _TEXT_ARGS:
        if isinstance(args.get(k), (int, float)) and not isinstance(args[k], bool):
            args[k] = str(args[k])
    return args


def handle_tool(name, args):
    args = _normalize_args(args)
    try:
        if name == "slack_channel":
            return handle_channel(args)
        if name == "slack_chat":
            return handle_chat(args)
        if name == "slack_files":
            return handle_files(args)
        if name == "slack_search":
            return api.search_messages(args["query"], args.get("sort", "timestamp"), args.get("cursor", ""), args.get("count", 20))
        if name == "slack_users":
            return handle_users(args)
        if name == "slack_drafts":
            return handle_drafts(args)
        if name == "slack_canvas":
            return handle_canvas(args)
        return {"error": f"Unknown tool: {name}"}
    except KeyError as e:
        return {"error": f"Missing required argument: {e}"}
    except Exception as e:
        return {"error": str(e)}


def main():
    """MCP server main loop."""
    for ln in sys.stdin:
        try:
            msg = json.loads(ln)
        except json.JSONDecodeError:
            continue

        method = msg.get("method")
        msg_id = msg.get("id")

        if method == "initialize":
            res = {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "slack-pat-mcp", "version": "0.1.20"}
            }
        elif method == "tools/list":
            res = {"tools": TOOLS}
        elif method == "tools/call":
            params = msg.get("params", {})
            result = handle_tool(params.get("name", ""), params.get("arguments", {}))
            res = {"content": [{"type": "text", "text": json.dumps(result, default=str)}]}
        else:
            res = {}

        response = {"jsonrpc": "2.0", "id": msg_id, "result": res}
        print(json.dumps(response), flush=True)


if __name__ == "__main__":
    main()
