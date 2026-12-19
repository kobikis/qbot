# The Assistant in software-factory: inventory (main at 272a37c, 2026-12-19)

Condensed from the Explore agent's report. Line counts come from `wc -l`.

## Size
About 52k lines, tests included.

**packages/assistant:** 13.6k source and 14.3k test lines (73 test files).
- zone: the runtimes (Agent SDK, Ollama, canned), memory, notes and lists, facts, access log, heartbeat and watch checks, tracked values, task steps, GitHub, MCP reads, web.
- gateway: 954 lines, plus MCP client, OAuth and transport, and the GitHub allow-list.
- factory: process-assistant 1252, container 420, the skills plugin, zone-code.
- protocol.ts 1118, gateway-protocol 858, Dockerfile.

**foreman:** 43 Assistant-only source files (8.6k lines) and 41 test files.
- Tasks and runtime: assistant-tasks, conversations, activity, ports/assistant.ts 690.
- Notes and lists: lists, assistant-lists.
- Memory and facts.
- To-dos: todos, todo-lines.
- Schedules: schedules, schedule-rules, tracked-values.
- Watches.
- Skills: skill drafts and proposals.
- MCP: mcp-connections 1235, mcp-oauth, mcp-operator.
- GitHub: github-actions, github-connection.
- Heartbeat and digest: assistant-heartbeat.
- Approvals: assistant-approvals.
- Telegram: telegram-bot, telegram-scope.

**Surfaces and web:**
- packages/telegram: 4.6k lines. All of it is the Assistant's except the OrderBlocked notice (spec #183).
- packages/slack is mixed. 5 source files and 16 of 33 test files are the Assistant's. slack-surface 1280 and render 1087 are mixed: 24 of 36 render functions are the Assistant's.
- apps/web: 98 files, 9.9k lines.
  - Pages: app/assistant/*, settings/assistant/* (mcp-connections 800).
  - Cards: model, GitHub and Telegram.
  - Routes: api/assistant/* (15 routes), api/connections/{assistant-model,github,mcp,telegram}, and the fakes.
  - Server: assistant-model, github-assistant, mcp-*, oauth-callback, telegram, one-time-code.

**Tests:** about 165 Assistant-only unit test files, and 31 of 79 e2e specs.

## Coupling
**foreman.ts (3.4k lines):**
- 11 Assistant modules.
- 13 of 29 command-switch cases.
- About 20 accessors.

**Other Foreman files:**
- commands.ts: about 27 Assistant command types.
- events.ts: 22 Assistant event types.
- inbox.ts: 5 Assistant kinds (AssistantAction, OrderSuggestion, AssistantSkill, Schedule, Watch).
- Mixed: drain.ts, recovery.ts (checkpoint keys), settings.ts (`morningDigest`), and connections.ts (`github-assistant`, `assistant-model` and `telegram` are in CONNECTION_NAMES). service/restart-drain waits for Tasks.

**Web, mixed:** server/foreman.ts builds ProcessAssistant, the heartbeat and the containers. Also mixed: server/connections.ts, nav-items, command-menu, settings/page (General is "what the factory and the Assistant share").

**Slack:** the factory uses it for Orders (StartOrder, Answer, Gates, Inbox and so on). The owner check and the claim flow are shared.

**Telegram:** the Assistant's, apart from the OrderBlocked notice.

**The Assistant depends on the factory for:**
- `order_status` (reads Orders and the Inbox);
- OrderSuggestion (becomes a StartOrder when approved);
- Assistant skills, read from the Brain at `skills/assistant/`;
- the Inbox, drain and Keychain.

**The factory depends on the Assistant for:** nothing in Orders, Runs or Gates.

**Skill Library:** shared code (skill-library.ts 1050, the web skill-library page 863, server/skills.ts), split into the `factory` and `assistant` libraries (#138/#139).

**MCP connections:** the Assistant's only (ADR-0017). /api/mcp is the Brain's server for Runs, a different thing.

**Owner login:** Google sign-in, owner-auth. It belongs to the factory.

## Persistent data
**Under ~/.local/share/software-factory:**
- `assistant/` holds:
  - memory/tasks.jsonl and memory/heartbeats.jsonl
  - notes/notes.jsonl and files (lists too)
  - facts/facts.jsonl
  - access-log.jsonl
  - workspace, home, claude, chat-attachments
- `assistant-skills/`
- In `state/foreman.json`, these checkpoint keys: assistant, assistantNotices, schedules, todos, watches, mcpConnections, the 5 Inbox kinds, and `budget.settings.morningDigest`.
- Event rows in `state/events.sqlite`.

**Elsewhere:** the Brain repo's skills/assistant/.

**Keychain** (`software-factory:connection:<name>`):
- `github-assistant-token`, `-grant` and `-notifications-token`
- `assistant-runtime`, `-anthropic-api-key`, `-claude-token`, `-model-id`, `-task-budget`, `-isolation`, `-ollama-url` and `-ollama-model`
- `mcp-<conn>-{header-token,oauth-refresh,oauth-client}`
- `telegram-bot` and `telegram-owner-user-id`
- 5 retired `google-assistant-*` entries

Shared with the factory: the slack-* entries.

## Docs
- ADRs that are the Assistant's only: 0013, 0015, 0016, 0017, 0021, 0022.
- Mostly the Assistant's: 0004 (trust zone).
- Mixed: 0003, 0005, 0007, 0009.
- GLOSSARY: 14 Assistant terms.
- docs/reference.md: `### Assistant`, lines 1130–1321. Mixed sections: Telegram, Slack, Connections, Skills, Restarts.
- README: `### The Assistant` and `### Telegram`.
- CLAUDE.md: 3 Assistant lessons.
