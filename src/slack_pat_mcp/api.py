"""Slack Web API wrapper using user token with form-encoded POST."""

import json
import os
import tempfile
import time
import uuid
from urllib.parse import urlparse

import requests

from .config import D_COOKIE, HEADERS, SESSION_HEADERS, XOXC_TOKEN
from .richtext import blocks_to_text, fallback_text, to_blocks

BASE = "https://slack.com/api"

# xoxp errors that the browser session can recover from: missing scopes, or a revoked/absent PAT
FALLBACK_ERRORS = {"missing_scope", "token_revoked", "token_expired", "invalid_auth", "not_authed", "account_inactive", "not_allowed_token_type"}


def _post(method: str, data: dict, headers: dict = HEADERS) -> dict:
    """POST to Slack API, retry once on 429, check response ok."""
    resp = requests.post(f"{BASE}/{method}", headers=headers, data=data, timeout=30)
    if resp.status_code == 429:
        wait = int(resp.headers.get("Retry-After", 1))
        time.sleep(wait)
        resp = requests.post(f"{BASE}/{method}", headers=headers, data=data, timeout=30)
    resp.raise_for_status()
    body = resp.json()
    if not body.get("ok"):
        if body.get("error") in FALLBACK_ERRORS and headers is HEADERS and XOXC_TOKEN and D_COOKIE:
            return _post(method, data, SESSION_HEADERS)
        needed = f" (token needs scope: {body['needed']})" if body.get("needed") else ""
        if body.get("error") == "not_allowed_token_type" and headers is SESSION_HEADERS:
            needed = " (the browser session token can't call this method; it needs a valid xoxp PAT with the method's scope)"
        raise RuntimeError(f"Slack {method}: {body.get('error', body)}{needed}")
    return body


def conversations_list(types: str, cursor: str = "", limit: int = 100) -> dict:
    """List conversations by type."""
    return _post("conversations.list", {"types": types, "cursor": cursor, "limit": limit})


def conversations_history(channel: str, cursor: str = "", limit: int = 20, oldest: str = "", latest: str = "") -> dict:
    """Get channel message history."""
    data = {"channel": channel, "cursor": cursor, "limit": limit}
    if oldest:
        data["oldest"] = oldest
    if latest:
        data["latest"] = latest
    return _post("conversations.history", data)


def conversations_replies(channel: str, ts: str, cursor: str = "", limit: int = 50, oldest: str = "", latest: str = "") -> dict:
    """Get thread replies, optionally only after oldest / before latest."""
    data = {"channel": channel, "ts": ts, "cursor": cursor, "limit": limit}
    if oldest:
        data["oldest"] = oldest
    if latest:
        data["latest"] = latest
    return _post("conversations.replies", data)


def conversations_open(users: str) -> dict:
    """Open a DM/group DM with comma-separated user IDs."""
    return _post("conversations.open", {"users": users})


def chat_post(channel: str, text: str, thread_ts: str = "") -> dict:
    """Post a message to a channel or thread; blocks carry the formatting, text is the notification fallback."""
    data = {"channel": channel, "text": fallback_text(text), "blocks": json.dumps(to_blocks(text))}
    if thread_ts:
        data["thread_ts"] = thread_ts
    return _post("chat.postMessage", data)


def chat_update(channel: str, ts: str, text: str) -> dict:
    """Update an existing message; blocks carry the formatting, as in chat_post."""
    # chat.update on the session token escapes <url|label> in text to &lt;...&gt;, so links only render via blocks
    return _post("chat.update", {"channel": channel, "ts": ts, "text": fallback_text(text), "blocks": json.dumps(to_blocks(text))})


def chat_delete(channel: str, ts: str) -> dict:
    """Delete a message."""
    return _post("chat.delete", {"channel": channel, "ts": ts})


def reactions_add(channel: str, timestamp: str, name: str) -> dict:
    """Add a reaction emoji to a message."""
    return _post("reactions.add", {"channel": channel, "timestamp": timestamp, "name": name})


def reactions_remove(channel: str, timestamp: str, name: str) -> dict:
    """Remove a reaction emoji from a message."""
    return _post("reactions.remove", {"channel": channel, "timestamp": timestamp, "name": name})


def search_messages(query: str, sort: str = "timestamp", cursor: str = "", count: int = 20) -> dict:
    """Search messages in the workspace."""
    data = {"query": query, "sort": sort, "count": count}
    if cursor:
        data["cursor"] = cursor
    return _post("search.messages", data)


def users_list(cursor: str = "", limit: int = 100) -> dict:
    """List workspace users."""
    return _post("users.list", {"cursor": cursor, "limit": limit})


def users_info(user: str) -> dict:
    """Get info for a single user."""
    return _post("users.info", {"user": user})


def users_profile(user: str) -> dict:
    """Get detailed profile for a user."""
    return _post("users.profile.get", {"user": user})


def users_profile_set(profile: dict) -> dict:
    """Set the authenticated user's profile (status, etc)."""
    return _post("users.profile.set", {"profile": json.dumps(profile)})


def usergroups_list() -> dict:
    """List all user groups in the workspace."""
    return _post("usergroups.list", {"include_users": "true"})


def files_list(channel: str = "", cursor: str = "", limit: int = 20) -> dict:
    """List files in workspace or channel."""
    data = {"count": limit}
    if channel:
        data["channel"] = channel
    if cursor:
        data["cursor"] = cursor
    return _post("files.list", data)


def files_info(file_id: str) -> dict:
    """Get info about a file."""
    return _post("files.info", {"file": file_id})


def _get_file(url: str) -> requests.Response:
    """GET a private file URL; Slack answers a bad token by redirecting to its login page, so retry with the browser session."""
    for headers in ([HEADERS, SESSION_HEADERS] if XOXC_TOKEN and D_COOKIE else [HEADERS]):
        resp = requests.get(url, headers={k: v for k, v in headers.items() if k != "Content-Type"}, timeout=60)
        # canvases download as HTML too, so only a redirect off the file host marks the login page
        if resp.ok and urlparse(resp.url).netloc == urlparse(url).netloc:
            return resp
    raise RuntimeError(f"file download failed (HTTP {resp.status_code} or Slack login page): no configured token can read this file")


def files_download(file_id: str, dest_dir: str = "") -> dict:
    """Save a file locally and return its path; small text files also return content."""
    f = files_info(file_id)["file"]
    url = f.get("url_private_download") or f.get("url_private")
    if not url:
        raise RuntimeError(f"{file_id} has no downloadable URL (mode={f.get('mode')})")
    mimetype = f.get("mimetype", "")
    resp = _get_file(url)
    folder = dest_dir or os.path.join(tempfile.gettempdir(), "slack-pat-mcp")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{file_id}_{os.path.basename(f.get('name') or 'file')}")
    with open(path, "wb") as out:
        out.write(resp.content)
    result = {"path": path, "name": f.get("name"), "mimetype": mimetype, "size": len(resp.content)}
    if (mimetype.startswith("text/") or mimetype in ("application/json", "application/xml")) and len(resp.content) <= 100_000:
        result["content"] = resp.content.decode("utf-8", errors="replace")
    return result


def files_delete(file_id: str) -> dict:
    """Delete a file."""
    return _post("files.delete", {"file": file_id})


def files_upload(channel: str, content: str, filename: str = "file.txt", title: str = "", snippet_type: str = "", thread_ts: str = "", initial_comment: str = "") -> dict:
    """Upload text content as a file, or as a snippet when snippet_type is set, using v2 upload flow."""
    content_bytes = content.encode("utf-8")
    # Step 1: Get upload URL
    url_data = {"filename": filename, "length": len(content_bytes)}
    if snippet_type:
        url_data["snippet_type"] = snippet_type
    url_resp = _post("files.getUploadURLExternal", url_data)
    upload_url = url_resp["upload_url"]
    file_id = url_resp["file_id"]
    # Step 2: Upload content to URL
    requests.post(upload_url, data=content_bytes, headers={"Content-Type": "application/octet-stream"}, timeout=30).raise_for_status()
    # Step 3: Complete upload
    files_data = json.dumps([{"id": file_id, "title": title or filename}])
    data = {"files": files_data}
    if channel:
        data["channel_id"] = channel
    if thread_ts:
        data["thread_ts"] = thread_ts
    if initial_comment:
        data["initial_comment"] = initial_comment
    return _post("files.completeUploadExternal", data)


def _session_post(method: str, data: dict) -> dict:
    """POST with browser session keys, required by the internal drafts API."""
    if not (XOXC_TOKEN and D_COOKIE):
        raise RuntimeError("drafts need SLACK_XOXC_TOKEN and SLACK_D_COOKIE (browser session) env vars")
    return _post(method, data, SESSION_HEADERS)


def _destination(channel: str, thread_ts: str = "") -> str:
    """Build the single-destination list drafts expect."""
    dest = {"channel_id": channel}
    if thread_ts:
        dest["thread_ts"] = thread_ts
    return json.dumps([dest])


def _padded_ts(ts: str) -> str:
    """Pad ts to 7 decimals; 6-decimal values fail with draft_has_conflict."""
    sec, _, frac = ts.partition(".")
    return f"{sec}.{frac.ljust(7, '0')}"


def drafts_list() -> dict:
    """List the user's active drafts, newest first."""
    # bare drafts.list returns the newest 10 rows incl. sent/deleted ones, and exposes no paging param, so ask for all active ones
    return _session_post("drafts.list", {"is_active": "true", "limit": "1000"})


def _get_draft(draft_id: str) -> dict:
    """Find one active draft by ID via drafts.list."""
    for d in drafts_list().get("drafts", []):
        if d["id"] == draft_id:
            return d
    raise RuntimeError(f"active draft not found: {draft_id}")


def drafts_create(channel: str, text: str, thread_ts: str = "") -> dict:
    """Create a draft in a channel/DM or thread."""
    return _session_post("drafts.create", {
        "blocks": json.dumps(to_blocks(text)),
        "destinations": _destination(channel, thread_ts),
        "client_msg_id": str(uuid.uuid4()),
        "file_ids": "[]",
        "is_from_composer": "true",
    })


def drafts_update(draft_id: str, text: str) -> dict:
    """Replace a draft's text, keeping its destination."""
    d = _get_draft(draft_id)
    dest = d["destinations"][0]
    return _session_post("drafts.update", {
        "draft_id": draft_id,
        "client_last_updated_ts": _padded_ts(d["last_updated_ts"]),
        "blocks": json.dumps(to_blocks(text)),
        "destinations": _destination(dest["channel_id"], dest.get("thread_ts", "")),
        "file_ids": "[]",
        "is_from_composer": "true",
    })


def drafts_delete(draft_id: str) -> dict:
    """Delete a draft."""
    d = _get_draft(draft_id)
    return _session_post("drafts.delete", {"draft_id": draft_id, "client_last_updated_ts": _padded_ts(d["last_updated_ts"])})


def drafts_send(draft_id: str) -> dict:
    """Post a draft's own blocks to its channel/thread, then delete it; the draft stays if the post fails."""
    # no drafts.send exists; reusing the stored blocks keeps boxes, tables and dividers exactly as drafted
    d = _get_draft(draft_id)
    dest = d["destinations"][0]
    data = {"channel": dest["channel_id"], "blocks": json.dumps(d["blocks"]), "text": fallback_text(blocks_to_text(d["blocks"]))}
    if dest.get("thread_ts"):
        data["thread_ts"] = dest["thread_ts"]
    posted = _post("chat.postMessage", data)
    result = {"ok": True, "channel": posted.get("channel"), "ts": posted.get("ts"), "draft_deleted": True}
    try:
        _session_post("drafts.delete", {"draft_id": draft_id, "client_last_updated_ts": _padded_ts(d["last_updated_ts"])})
    except Exception as e:
        result.update(draft_deleted=False, warning=f"message sent but the draft was not deleted: {e}")
    return result


def canvas_html(canvas_id: str) -> tuple:
    """Return (file info, HTML) of a canvas via its file download, which works on the browser session too."""
    f = files_info(canvas_id)["file"]
    if f.get("filetype") != "quip":
        raise RuntimeError(f"{canvas_id} is not a canvas (filetype={f.get('filetype')})")
    return f, _get_file(f.get("url_private_download") or f["url_private"]).text


def _markdown(text: str) -> dict:
    return {"type": "markdown", "markdown": text}


def canvases_create(title: str, markdown: str, channel: str = "") -> dict:
    """Create a canvas, optionally tabbed in a channel."""
    data = {"title": title, "document_content": json.dumps(_markdown(markdown))}
    if channel:
        data["channel_id"] = channel
    return _post("canvases.create", data)


def canvases_edit(canvas_id: str, operation: str, markdown: str = "", section_id: str = "") -> dict:
    """Apply one edit: insert_at_start/insert_at_end, insert_before/insert_after/replace/delete a section."""
    change = {"operation": operation}
    if markdown:
        change["document_content"] = _markdown(markdown)
    if section_id:
        change["section_id"] = section_id
    return _post("canvases.edit", {"canvas_id": canvas_id, "changes": json.dumps([change])})


def canvases_sections_lookup(canvas_id: str, contains_text: str = "", section_types: str = "") -> dict:
    """Find section ids by text and/or type (h1, h2, h3, any_header)."""
    criteria = {}
    if contains_text:
        criteria["contains_text"] = contains_text
    if section_types:
        criteria["section_types"] = section_types.split(",")
    return _post("canvases.sections.lookup", {"canvas_id": canvas_id, "criteria": json.dumps(criteria)})


def canvases_delete(canvas_id: str) -> dict:
    """Delete a canvas."""
    return _post("canvases.delete", {"canvas_id": canvas_id})
