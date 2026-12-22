# qbot

## Agent skills

### Issue tracker

Issues and specs live in GitHub Issues (kobikis/qbot), via the gh CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default five roles: needs-triage, needs-info, ready-for-agent, ready-for-human, wontfix. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: root GLOSSARY.md + docs/adr/. See `docs/agents/domain.md`.

## Layout

- `src/qbot/`: the Python package. Built with uv (`pyproject.toml`, `uv.lock`), Python 3.14.
  - `src/qbot/agent/`: the untrusted agent (its image holds only this, `docker/agent.Dockerfile`); it imports nothing else of qbot.
  - `src/qbot/gateway/`: the agent's only way out (model call, checkpoints, qbot's tools); `src/qbot/container/`: the locked-down container; `src/qbot/tasks/`: Tasks and their live progress; `src/qbot/conversations/`: Conversations (each is the agent's thread), the queue behind a working Task, and the private-read flag.
  - `src/qbot/notes/`: Notes and their Attachments (files under `<data dir>/attachments/`), full-text search (`search.py`), and `search_notes`, the agent's only Note tool.
  - `src/qbot/lists/`: Lists, Notes with items: `items.py` (the words and limits, pure, every Surface), `store.py`, `chat.py` (`list …` replies for every Surface), and the agent's `add_list_items` and `change_list_value` (a Proposal).
  - `src/qbot/telegram/`: the Telegram bot: `api.py` (the Bot API; the token only ever in `HttpBotApi`'s address), `polling.py` (long polling, never a webhook), `bot.py` (what it answers: only the paired Owner, in a private chat), `words.py` (everything it says, fitted to one 4096-character message), `store.py` (its messages, chats and posts, so replies and buttons survive a restart), `service.py` and `routes.py` (Settings → Telegram; its pairing code is `qbot.surfaces.owners`). Tests drive it through `tests/support/fake_telegram.py`.
  - `src/qbot/slack/`: qbot's own Slack app: `rich_text.py` (Markdown to Block Kit rich text, ported), `api.py` (the Web API; tokens only in the Authorization header), `socket_mode.py` (Socket Mode, never a public URL), `connection.py` (the manifest and the token checks), `render.py` (everything it shows, with its buttons), `surface.py` (what it answers: only the claimed Owner), `service.py` and `routes.py` (Settings → Slack). Tests drive it through `tests/support/fake_slack.py`.
  - `src/qbot/surfaces/`: what Slack and Telegram share, knowing neither: `owners.py` (the one-time claim/pairing code; Slack's Owner), `words.py` (progress, cost, `note …`), `actions.py` (buttons: decide a Proposal or offer, change a to-do, tick a List item, save as skill), and, used by Slack so far, `places.py` and `delivery.py` (where a Task answers, and sending what is due: answers, Proposals, offers, a Schedule's runs, decisions made elsewhere).
  - `src/qbot/memory/`: Memory: each finished Task is remembered when it ends (`task_end.py`; request, a short summary of the answer, its external/private marks, file names only), unless paused; the agent's `recall` (a private read; recalling an entry from external content marks the Task external); Settings → Memory reviews, forgets and pauses it.
  - `src/qbot/mcp/`: MCP connections (ADR-0004 amendments), run in the app, never the agent: `service.py` (`McpConnections`, `app.state.mcp`: Settings → Connections' changes, OAuth and header-token sign-in with tokens in the Keychain, and each usable tool as a gateway tool `<connection>__<tool>` through `ToolRegistry.add_source`), `client.py` (Streamable HTTP), `net.py` (public HTTPS only), `oauth.py`, `store.py`, `official.py`. Tests reach `tests/support/fake_mcp.py` through `create_app(mcp_network=McpNetwork(transport=...))`.
  - `src/qbot/github/`: GitHub, read only, through the gateway (ADR-0001 amendment qbot#17): `allow_list.py` (the only paths it sends GETs to), `client.py`, `service.py` (`app.state.github`, the `GitHub` service: reads the tokens from the Keychain on each call), `reads.py` (search, read, file, CI, notifications: the seam other areas call), `token_check.py` and `connection.py` (Settings → GitHub), and the agent's `github_*` tools (private reads, outbound to github.com, external content).
  - `src/qbot/watches/`: Watches (ADR-0002 amendment qbot#19): `rules.py` (the Owner's `watch …` words and every Surface's words, pure), `checks.py` (the model-free reads: Gmail and Calendar through `McpConnections.read_on`, GitHub's unread notifications), `service.py` (approve, pause, resume, delete; what each has seen; firings and limits), `timer_jobs.py` (checks due watches, fires notices with `TaskService.tell` and instructions with `TaskService.start`), `chat_commands.py`, `inbox_kinds.py`, `routes.py`, and the agent's `propose_watch` (`gateway_tools.py`, qbot#59), a Proposal kind whose words are the Owner's own `watch …` words, read by `parse_watch_words`; `qbot.schedules.gateway_tools.propose_schedule` (qbot#56) is its Schedules twin. Both say "Proposed after reading external content" first when the Task did (`qbot.tasks.external_reads.proposed_after`), and answer where the proposing Task answers (`qbot.surfaces.places.task_thread`).
  - `src/qbot/replies/`: Replies (qbot#53): the agent's `propose_reply`, a Proposal kind whose body the Owner edits in the web Inbox before Send or Save as draft; the app then calls the Gmail connection's `reply` or `create_draft` itself (`gmail.py` holds the argument shapes; `McpConnections.call_approved` takes an Ask tool, since the approval is the Ask). Telegram and Slack add Edit…, a link to `/inbox/<id>`. An edited Send is kept as an example of the Owner's voice (`examples.py`, the last 20, none while Memory is paused), read only through the agent's `reply_examples` (a private read) and listed and forgotten under Settings → Memory (`routes.py`, `web/src/pages/settings/reply-examples.tsx`).
  - `src/qbot/importer/`: the one-time import from software-factory (`make import-from-software-factory`, qbot#22; the Owner's steps are `docs/cutover.md`): `sources.py` reads software-factory's files read-only, by named fields only, so no secret comes; `run.py` writes each item and its `imported` marker in one transaction through the areas' `import_*` functions (idempotent; a dry run imports into a scratch copy of the database). Imported Schedules and Watches are paused; MCP connections come without a secret and offer no tool until listed. Tests use `tests/fixtures/software-factory/`, never the real folders.
- `tests/`: pytest, one `test_<area>.py` per area, through public seams (e.g. FastAPI's `TestClient` on `create_app()`).
- `web/`: the UI (Vite, React, TypeScript, Tailwind, shadcn/ui). Unit tests sit beside the code as `*.test.tsx` (Vitest, jsdom); e2e tests are `web/e2e/*.spec.ts` (Playwright).
  - A long list of cards folds with `CollapseToggle` and `CollapseAll` (`web/src/components/ui/collapsible.tsx`) and `useOpenCards` (`web/src/lib/open-cards.ts`): each card's open state is remembered in localStorage by kind and name, and a card opens anyway when something new needs the Owner.
- `make check` runs everything; `make dev` runs FastAPI with reload plus Vite; `make help` lists the rest. The e2e server's port is `QBOT_E2E_PORT`.
- How to boot and test it from a sandbox: `docs/agents/run-recipe.md`.
- Extending the app: an area's API is `src/qbot/<area>/routes.py` exporting `router` (found by `qbot.routing`, behind the session); its tables are a new `src/qbot/migrations/NNNN_<area>_<what>.sql`; a Settings section is a new file in `web/src/pages/settings/sections/`; a place's sub-pages are nested routes in its own `web/src/pages/<place>/page.tsx`. Fakes for e2e go in `tests/e2e_app.py`.
- A tool the agent calls is a **gateway tool**: `src/qbot/<area>/gateway_tools.py` exporting `tools = [GatewayTool(...)]` with a strict `ToolInput` model and caps (see `qbot.gateway.tools`). The agent learns it from the gateway; its image doesn't change. It must be safe to run twice: a Task resumed after the agent stopped re-runs the step that was under way.
- A gateway tool that reads the Owner's private data sets `private_read=True`; one whose call leaves qbot (an MCP connection's tool, GitHub, a web-page fetch) sets `outbound=Outbound(name=, operator=)`. The gateway closes outbound tools of other operators after a private read (`qbot.gateway.private_reads`, ADR-0004 amendment); never mark a tool that sends data out without `outbound`.
- A Proposal the **app** opens from the Owner's own chat words, with no Task behind it (a watch), is an `AppProposalKind` in the area's `inbox_kinds.py` (`kinds = [...]`), opened with `qbot.inbox.store.open_app_proposal`; the Inbox calls its `decided(db, ref, approved, now)`. Its view has `taskId: null`.
- A Task qbot answers itself with no model (a watch's notice) is `TaskService.tell(text, answer, then=)`: done at once, a Conversation of its own, `plain` (never rendered as Markdown on any Surface).
- A **Proposal kind** (something the agent may only propose: a Fact, a List value change, a Skill…) is a gateway tool with `proposal=ProposalKind(id=, label=, describe=)` (and `approve=` for the Approve button's word, "Remember" for a Fact), in the area's own `gateway_tools.py`. The agent pauses before each call (`interrupt_on`), the Inbox shows `describe`'s words, and the gateway runs the tool only once the Owner approves (`qbot.inbox`, ADR-0003 amendment).
- The Owner's Facts end every Task's system prompt: `FactsMiddleware` (`qbot.agent.facts`) stays the last middleware in `qbot.agent.run` (ADR-0003 amendment).
- **One rule for the database** (`qbot.db`), for every write path (routes, Tasks, gateway checkpoints and tools, the timer, chat commands):
  - Every write transaction takes the write lock when it begins (`BEGIN IMMEDIATE`), so it waits for other writers instead of failing.
  - Sync code (a `def` route, a worker thread) writes with `DbDep` or `with database.connect()`.
  - Async code never waits for the lock on the event loop: it writes in `async with database.transaction()`, reads with `database.read()`, or calls sync code through a worker thread. `connect()` raises on the loop, and an `async def` route can't take `DbDep` (`tests/test_db_locking.py`).
  - A gateway tool's sync `run` gets a write transaction in a worker thread. An async `run` gets a read-only `ctx.db` and writes in its own short `transaction()`, never across a slow await. A tool that raises is rolled back and reported (a line under the answer, the model told, the log), never silent.
  - Giving the lock back never needs a worker thread (those may all be waiting for the lock). `qbot.db` logs any transaction that holds or waits for the lock over `SLOW_LOCK_SECONDS`, naming where it began: read that first when "database is locked" shows up.
- When the agent is down, Tasks queue and a Task in flight resumes once (`qbot.tasks.service`). A Playwright spec that disturbs the whole app (the agent going down) is a `web/e2e/*.after.spec.ts`, run after every other spec.
- Days and times are told in the Owner's time zone, `qbot.time_zone.owner_time_zone()` (`QBOT_TIME_ZONE`, else the Mac's): Schedules, Watches, To-dos' "today" and the system prompt's "Today is …" line.
- Work the app does on its own clock (Schedules' runs, Watch checks) is a **timer job**: `src/qbot/<area>/timer_jobs.py` exporting `jobs = [TimerJob(...)]` (see `qbot.timer`). Tests tick it with a `FakeClock`.
- Words the app answers itself in chat, with no model (`schedule …`, `schedules`), are **chat commands**: `src/qbot/<area>/chat_commands.py` exporting `commands` (see `qbot.chat_commands`).
- A tool's app-side service (GitHub's `app.state.github`) reaches it as `ctx.state`; a tool that can't do what was asked raises `ToolRefused(words)`, and nothing is recorded for that call (`qbot.gateway.tools`).
- A gateway tool that hands the model words that may come from outside (mail, a web page, a List holding the agent's items) marks the Task with `qbot.tasks.external_reads.mark` before it returns them.
- An area's part of one Task's system prompt is `src/qbot/<area>/task_prompt.py` exporting `prompt_part(db, task_id)` (see `qbot.tasks.prompt`).
- What an area does when a Task ends (done or failed) is `src/qbot/<area>/task_end.py` exporting `task_ended(db, now, task_id, status)` (see `qbot.tasks.ended`).
- The Owner's Skills reach the agent through the gateway (`/skills/list`, `/skills/read`), never a mount: see `qbot.agent.skills` and the ADR-0003 amendment.
- To drive the agent in a test, pass `agent_runner=lambda gateway: InProcessAgentRunner(gateway, <model factory>)` (`qbot.tasks.runner`) with a scripted model from `qbot.agent.fake_model`, or `through_gateway(gateway)` for the agent's real Claude/Ollama client against fakes (`create_app(anthropic=..., ollama_transport=...)`, `tests/support/fake_anthropic.py`, `fake_ollama.py`).
- Settings → Model (`src/qbot/model/`) chooses each Task's model when it starts; the gateway meters Claude's usage against the per-Task budget (`qbot.gateway.usage`), capped by what is left of the monthly limit (`qbot.model.monthly`). On Claude a Task runs on the routine model or the model for harder requests (`qbot.model.routing`, ADR-0006): a Task the app starts on its own passes `TaskService.start(..., origin="schedule" | "watch")` and runs on the routine model; the Owner's are routed by the app's own short question to Claude, unless they name a model.

## Rules

- **The trust model is the product.** Read `docs/adr/0001`–`0004` before touching the agent, the gateway, tools, MCP or approvals.
  - The agent container never gets a secret or a mount of Owner data.
  - Everything the model writes is parsed strictly, capped and shown as plain text.
  - Nothing the model proposes takes effect without the Owner.
- **Never put secrets in the repo, an env file, a log line or a test.** Secrets live in the macOS Keychain, through `qbot.secret_store.SecretStore` (a fake in tests). Never run `security` against the Keychain from an agent, and never print a token value.
- **Only the login is public.** Every `/api` route needs the Owner's session; `tests/test_auth.py` fails if a new one doesn't. Never add a way to skip the passkey check outside `tests/`.
- **Default tests use fakes only:** a scripted chat model, and fake Slack, Telegram, GitHub, MCP and Ollama. Contract tests against real services are opt-in and run by the Owner.
- **Exact pins** for every dependency, Python and npm, and for deepagents, langchain and langgraph above all (ADR-0003). Upgrade them only in a ticket of their own. No Dependabot or Renovate. uv and npm skip releases under 3 days old (`exclude-newer` in `pyproject.toml`, `web/.npmrc`), and npm runs no install scripts.
- **Run `make check` before every PR.** It covers ruff, pyright, pytest, Vitest and Playwright.
- **Commit with explicit paths.** Never `git add -A`.
- **main is protected.** PRs merge only when the Owner says "merge".
