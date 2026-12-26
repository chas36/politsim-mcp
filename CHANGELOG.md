# Changes

## 0.3.0a1 (preview, 2026-12-26)

- Two new optional features, `forum_publish` and `conversation_publish`: publishing through MCP without visiting the site, in two steps
  (`player_prepare_*`, then `player_publish`). Each needs its own scope of the key and its own switch on the forum.
- `player_publish` never publishes twice; `player_publish_status` tells what happened when an answer was lost.
- The confirmation guards against a mixed-up or outdated text. It does not prove that a human agreed.
- Settings of 0.1 and 0.2 behave as before and offer no new tool.
- Canonical HTTPS API routes, strictly separated query parameters, no redirect following.
- Five publication operations passed on isolated XenForo 2.3.6 beta, including stale targets, revoked permissions and flood controls.
- Restricted XenForo 2.3.7 production forum pilot passed thread creation, reply and own-post edit. The two publication switches were off again after the pilot; public key issuance has not opened.
- GPL-3.0-only player client; administrative connector and forum backend are not included. Windows and OAuth are not yet supported.

## 0.2.0a2 (preview, 2026-12-25)

- Optional scopes for reading the player's own conversations and preparing forum/DM drafts.
- Publication needs the player's authenticated browser confirmation; API cannot approve or publish.
- Tested on an isolated XenForo 2.3.6 beta, including stale edits, moving targets, changed recipients, simultaneous confirmation, expiration, and six RU/EN mobile form views.
- Production is not deployed; Windows, OAuth, remote MCP, and editing DMs remain unavailable.
- The public connector is licensed GPL-3.0-only.
