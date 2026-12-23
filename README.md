# slack-pat-mcp

MCP server for personal Slack access using user tokens (xoxp-). 4 tools covering channels, DMs, chat, search, and user management.

## Install

```bash
uvx slack-pat-mcp
```

## Claude Code Config

```json
"slack": {
    "command": "uvx",
    "args": ["slack-pat-mcp"],
    "env": {
        "SLACK_USER_TOKEN": "xoxp-...",
        "SLACK_TEAM_ID": "T..."
    }
}
```

## Tools

- **slack_channel** — list, list_dms, history, thread, open_dm. Tables, buttons and other blocks are rendered into the message text; `raw=true` returns Slack's untouched JSON; thread takes `oldest`/`latest` (the parent is always included)
- **slack_chat** — post, update, delete, react_add, react_remove (`emoji` can be a comma-separated list). Text is Slack mrkdwn; a line that is only `---` becomes a divider, like the composer's Divider button (drafts too); `:::Title` … `:::` wraps lines in a collapsed box readers click to open (`:::+Title` starts open; post, update and drafts; max 150-char title); a markdown table (`| a | b |` row, then a `|---|---|` row) becomes a real Slack table, so edits keep tables
- **slack_search** — search messages with Slack syntax
- **slack_files** — list, info, upload, delete, download. upload posts text as a snippet (`snippet_type` for syntax, e.g. python; optional `thread_ts` and `initial_comment`); download saves a file locally, returns its path (text files also return content). Messages from history/thread include their `files` and `attachments`
- **slack_users** — list, info, profile, usergroups, set_status
- **slack_canvas** — read (canvas as markdown, optional section ids; works on the browser session), create, edit (insert/replace/delete sections with markdown), lookup, delete. All but read use Slack's canvas API, which only accepts an xoxp PAT with `canvases:read`/`canvases:write`
- **slack_drafts** — create, list, update, delete, send (posts the draft exactly as stored to its channel/thread, then deletes it); text is Slack mrkdwn (bold/italic/strike/code, lists, quotes, code blocks, links, mentions, emoji), converted to rich_text (needs browser session keys below)

## Drafts (optional)

Slack's drafts API rejects xoxp tokens, so drafts use your browser session. In `app.slack.com` DevTools:

- `SLACK_XOXC_TOKEN` — Console: `Object.values(JSON.parse(localStorage.localConfig_v2).teams).map(t => [t.name, t.token])`
- `SLACK_D_COOKIE` — Application → Cookies → `https://app.slack.com` → `d` (copy as-is, URL-encoded)

These are unofficial and stop working when you sign out of Slack in that browser.

When set, they are also the fallback for any call where the xoxp token fails with a missing scope (e.g. `set_status` without `users.profile:write`) or an auth error (revoked/expired/unset token), so every tool keeps working on the browser session alone.

## Required Slack OAuth Scopes (User Token)

channels:read, channels:history, groups:read, groups:history, im:read, im:history, im:write, mpim:read, mpim:history, mpim:write, chat:write, reactions:read, reactions:write, search:read, users:read, users:read.email, users.profile:read, users.profile:write, usergroups:read, canvases:read, canvases:write
