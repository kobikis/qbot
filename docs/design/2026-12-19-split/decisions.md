# qbot split: decisions (grilling, 2026-12-19)

Owner's request: move the Assistant out of software-factory into a new repo, qbot. qbot is built on LangChain deepagents, with a Python backend and its own UI in the same repo. software-factory keeps the factory capabilities only, and its UI drops the Assistant.

## Round 1 (all recommendations accepted)
- **Q1 Name:** qbot is the product, the repo and the agent. qbot's glossary drops the "Assistant" prefix: Task, Note, List, Fact, To-do, Schedule, Watch, Skill. software-factory's glossary loses every Assistant term.
- **Q2 Clean break:** nothing is shared at runtime. There is no shared Foreman, events, Inbox or login, and neither app calls the other. A qbot tool for talking to the factory may come later.
- **Q3 Order:** build qbot first, switch schedules, Slack and Telegram to it, and remove the Assistant from software-factory last, in a final PR.
- **Q4 Data:** a one-time import at cutover of notes and attachments, lists, facts, to-dos, schedules with tracked values, watches, Assistant skills and memory. Old conversations and Task history are not imported.
- **Q5 Models:** Claude through the Anthropic API (the default) and Ollama locally, chosen in settings.
- **Q6 UI:** a FastAPI backend plus a React/Vite single-page app, in one repo, served by FastAPI as one process. Today's React/shadcn components are ported.
- **Q7 Repo:** a private `kobikis/qbot` at `~/PycharmProjects/qbot`, with the same conventions as software-factory: issues as specs and tickets, GLOSSARY.md and docs/adr, CLAUDE.md, GitHub Actions CI, a protected main, and merges only on "merge".
- **Q8 Builder:** spec and tickets, built by me with implementer agents in worktrees. The factory may build later tickets once qbot has a Run Recipe.

## Round 2 (all recommendations accepted)
- **Q9 Words:** the agent's working checklist (deepagents `write_todos`) is a **Plan** with steps. Work handed off (the deepagents `task` tool) is a **Subagent** run. To-do and Task keep their qbot meanings, and library tool names stay inside the code.
- **Q10 Storage:** one SQLite database under `~/.local/share/qbot/` with full-text search for notes, and deepagents' SQLite checkpointer for threads. Attachments are files.
- **Q11 Tooling:** uv, ruff, pyright strict, pytest, and the newest Python deepagents supports. The UI uses Vitest and Playwright. One `make check` runs everything, locally and in CI.
- **Q12 UI access:** 127.0.0.1 only, on its own port, with its own owner login. On the phone, Telegram.
- **Q13 Secrets:** macOS Keychain under a qbot service name, pasted in qbot's Settings. The factory's Assistant Keychain entries are deleted at cutover.
- **Q14 Surfaces:**
  - qbot gets its own Slack app. The factory keeps its app for Orders only, without ask, note, todo, list, schedule or watch.
  - The Telegram bot moves to qbot. The factory drops Telegram, and its OrderBlocked notice goes to Slack only.

## Round 3 (all recommendations accepted)
- **Q15:** `order_status` and Order suggestions are dropped. A tool for talking to the factory could come later.
- **Q16:** qbot has its own Skill library: a folder in qbot's data dir, at fixed versions, with on/off switches and a Skills page. "Save as skill" still needs approval. Assistant skills, the digest skill included, are imported at cutover.
- **Q17:** qbot has its own Inbox for everything it proposes: chat schedules and watches, proposed Skills, MCP Ask calls, GitHub writes and list value changes. It shows in the UI, with Approve/Reject buttons in Slack and Telegram. The factory's Inbox keeps factory items only.
- **Q18:** the morning digest is an ordinary Schedule that uses the digest Skill. There's no `morningDigest` setting.
- **Q19:**
  - Before cutover: questions with progress and conversations, Claude and Ollama, notes and lists with attachments, facts, memory, to-dos, schedules with tracked lines and Edit, watches, MCP with Off/Ask/On, GitHub reads and notifications, Skills with Save as skill, the Inbox, Slack, Telegram, the web, and the import.
  - After cutover: the Activity log, approved GitHub writes, tracked-value charts.
- **Q20:** software-factory ADRs 0013, 0015, 0016, 0017, 0021 and 0022 are marked "Superseded: moved to qbot", and the mixed ones are trimmed. qbot writes fresh ADRs that cite their origins.
- **Q21:** keep the trust zone. The agent runs in a Docker container with no secrets. A gateway holds every token and lets through only allowed calls.
- **Q22:**
  - **Use from deepagents:** the agent loop; Plan (TodoListMiddleware turned on); Subagents (with the private-read middleware on each, and the default general-purpose one replaced); Skills (with a subclass that rescans every run, until #5416 is fixed); summarisation; `interrupt_on` as the only approval mechanism (because of #8471); a SQLite checkpointer; and the StateBackend as per-conversation scratch space, with large tool results offloaded there.
  - **qbot's own:** Facts injection, recall of past Tasks, note and list search, to-dos, GitHub, MCP Off/Ask/On, and private-read closing.
  - **Not used:** MemoryMiddleware (#6122, and the model writing its own trusted memory), the Filesystem and shell backends, and code execution.
  - **Later ticket, maybe:** a shell inside the container, with the container as the sandbox.
- **Q23:** exact pins for deepagents, langchain and langgraph. Upgrades only via their own ticket with full tests, and no auto-bumps.

## Round 4 (all recommendations accepted)
- **Q24 Processes:**
  - **The qbot app (trusted):** one Python process under launchd as `local.qbot`. It runs the UI and API on 127.0.0.1, Slack, Telegram, the schedule and watch timer, the Inbox and the Keychain secrets. It also runs the gateway, on a port that only the agent's Docker network can reach.
  - **The qbot agent (untrusted):** a Docker container running deepagents and qbot's tools, holding no secrets. Its only network route is the gateway.
  - **Tests and dev:** the agent runs in-process with fakes, and no Docker.
- **Q25 Data ownership:** all Owner data is in the app's SQLite database. The agent reads only through typed gateway calls: search notes and lists, facts, recall, to-dos. It writes only Proposals, plus the allowed automatic adds (to-dos and list items, tagged).
  - **Q25a:** the deepagents checkpointer saves into the app's database through the gateway, so a dead container loses nothing.
  - **Q25b:** while the agent is down:
    - the app restarts the container;
    - new Tasks, schedule runs and ask-watches queue, with an "agent restarting" reply;
    - a Task in flight resumes once, then fails with "ask again";
    - model-free features keep working: UI, notes, lists, to-dos, approvals, watch checks, tell-me notices;
    - if Docker Desktop is down, the owner is told and the queue waits.
- **Q26 Build order:** one spec in kobikis/qbot, built in phases:
  1. Skeleton: repo, CI, app, container, gateway, Claude and Ollama, one web question with progress.
  2. Conversations, notes and lists with attachments, facts, memory, to-dos, Inbox.
  3. Skills with Save as skill, MCP with Off/Ask/On and private-read closing, GitHub reads and notifications.
  4. Schedules with Edit and tracked lines, watches.
  5. Slack (its own app) and Telegram.
  6. Import and cutover.

  After that, a separate spec in software-factory removes the Assistant.
- **Q27 Testing:** a scripted fake model and fakes for every service. No real tokens or services in default tests. Contract tests are opt-in and run by the owner only. TDD, and `make check` before every PR.
- **Q28 Cutover day:**
  1. Stop the factory Assistant (pause its schedules, disconnect Telegram).
  2. Import into qbot.
  3. Connect Telegram, Slack, MCP and GitHub in qbot.
  4. Run the checklist.
  5. Merge the software-factory removal PR last.

  To roll back, reconnect Telegram in the factory.

## Round 5 (all recommendations accepted)
- **Q29 Login:** a passkey (Touch ID) registered on first visit, with a one-time recovery code. Local-only, with 30-day sessions.
- **Q30 Freeze:** the software-factory Assistant gets fixes only until cutover. Open Assistant issues (e.g. #251) are transferred to kobikis/qbot once it exists.
- **Q31 Defaults:**
  - UI on 127.0.0.1:3100.
  - Slack in Socket Mode.
  - A per-Task budget ($1 by default, set in Settings).
  - Google services only via MCP to Google's own servers.
  - Web pages fetched through the gateway, under today's rules.
  - New issues: describe images (#251) and a shell in the container.
  - The repo has a README, CLAUDE.md, GLOSSARY, ADRs and a Run Recipe.
- **New branch:** integrate Pipedream, or another integrations hub. Research is under way, in integrations.md.
- **Q32 Hub purpose:** (a) reading more apps and (b) actions with approval. No triggers needed for now.
- **Q33 (revised):** no app list up front. Adding an app is a few clicks in Settings → Connections → Add app: pick it, sign in, and its tools appear. Removing an app revokes its login. The hub is chosen on token custody, per-app operator separation, logging and privacy, cost, and self-hosting, not on app count.
- **Q34 Reads vs actions:**
  - Every hub tool starts at Ask.
  - Each app has an "Allow all reads" button that turns its read tools On.
  - Actions (send, create, change, delete) stay at Ask. The owner can switch one On only past a warning, and private-read closing still applies.
  - A tool counts as a read only if MCP labels it `readOnlyHint`. Unlabelled tools count as actions. The owner may relabel a tool by hand.
- **Q36 Hubs:** the owner said no hub, of any kind. qbot connects apps only through MCP servers the owner adds. No Pipedream, Zapier, Composio, n8n or others, and no hub-specific operator rules.
