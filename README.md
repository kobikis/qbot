# qbot

qbot is a personal assistant for one Owner, running on their Mac. It:
- answers requests;
- keeps the Owner's notes, lists, facts and to-dos;
- runs schedules and watches;
- reaches other apps through MCP servers, acting only with the Owner's approval.

You talk to it in its web UI, in Slack and in Telegram.

**Status:** being built. The design was settled on 2026-12-19, when qbot was split out of [software-factory](https://github.com/kobikis/software-factory)'s Assistant. See the spec issue and `docs/design/2026-12-19-split/`.

## Shape

| Part | What it is |
|---|---|
| **qbot app** (trusted) | One Python (FastAPI) process run by launchd. It holds the UI, the API, Slack, Telegram, schedules and watches, the Inbox, the SQLite database with all Owner data, the Keychain secrets, and the gateway |
| **qbot agent** (untrusted) | A Docker container running [LangChain deepagents](https://github.com/langchain-ai/deepagents) and qbot's tools. It holds no secrets and no data, and its only route out is the gateway |
| **UI** | React + TypeScript (Vite), served by the app on `127.0.0.1:3100` and used at http://localhost:3100, signed in with a passkey |

[![How qbot works: the Owner's message becomes a Task, which runs in the untrusted agent's container; the agent's only route out is the gateway, and its Proposals wait in the Inbox for the Owner](docs/images/architecture.svg)](docs/images/architecture.svg)

A message becomes a Task, handed to the agent's container with a key of its own. The gateway checks that key, the
Task's limits and any approval on every call, then runs the tool in the app. When the agent makes a Proposal, the
Task pauses in the Inbox until you decide. When it needs an answer from you mid-Task, it asks: your next message in
that chat, a suggested answer or Skip lets it carry on.

Why it's shaped this way: `docs/adr/`. The words it uses: `GLOSSARY.md`.

## Licence

MIT: see [LICENSE](LICENSE).

## Develop

You need [uv](https://docs.astral.sh/uv/) and Node 26.

```sh
make deps    # Python and UI dependencies, from the lockfiles
make dev     # FastAPI with reload, plus Vite with hot reload proxying /api to it
make check   # ruff, pyright, tsc, pytest, Vitest and Playwright: run before every PR
```

`make dev` keeps its database in `.dev-data/` and runs the agent in-process on a scripted fake model (no
Docker, no Claude); open http://localhost:5173. `make help` lists every target.

## Run it on your Mac

```sh
make install-service   # builds the UI, then writes and loads the launchd agent local.qbot
make restart           # restarts it
make logs              # follows its log (~/Library/Logs/qbot/service.log)
```

Open http://localhost:3100. On the first visit, register a passkey (Touch ID) and save the recovery code it
shows once. The code signs you in once if you lose the passkey; it then removes your passkeys, gives you a
new code and asks you to register a new passkey. Sessions last 30 days and only work from this Mac.

qbot's agent runs in Docker Desktop, from an image you build once and again after each update:

```sh
make agent-image   # builds qbot-agent; qbot refuses a stale image and says to run this
```

To talk to qbot instead of typing (Slack clips, Telegram voice messages, **Record** in web chat; Hebrew and
English, up to 5 minutes each), set up hearing once:

```sh
make hearing         # builds the image that opens recordings, and downloads the transcriber's models (about 3.7 GB)
make hearing-smoke   # optional: the Mac speaks a sentence in each language, and qbot writes it down
```

Recordings are written down on this Mac, by ivrit.ai's Whisper for Hebrew and OpenAI's for English: no
transcription service gets the audio, and qbot doesn't keep it. The words then go to the model like a typed
question. In Slack and Telegram only what you recorded yourself is heard, not an audio file or a forwarded
message.

Choose the model in Settings → Model:
- **Claude** (the default, Sonnet 5.6): paste your Anthropic API key there, and **Check** it with one tiny
  request. It stays in the Keychain (listed in Settings → Secrets as `anthropic-api-key`): the agent never
  sees it, because its model calls go through the gateway (`127.0.0.1:3180`, `QBOT_GATEWAY_PORT`), which adds
  it. Each Task stops at its budget ($1 unless you set another, from $0.05 to $20), estimated from the
  tokens Claude reports, and its cost shows under its answer (not in Slack, where answers
  are kept short).
- **Ollama**, on this Mac: its address (`http://127.0.0.1:11434`) and a model that can use tools. **Check
  Ollama** lists its models and tries one. The gateway forwards the agent's calls to it; cloud models are
  refused. qbot sets the model's context size (`num_ctx`, at most 32,768) from what Ollama says of it.

A change takes effect on the next Task.

Schedules run in this Mac's time zone (override with `QBOT_TIME_ZONE`, an IANA name such as
`Asia/Jerusalem`); qbot checks for due runs every 10 seconds (`QBOT_TIMER_SECONDS`). The morning digest is
an ordinary Schedule (one asked for in chat waits for your approval in the Inbox), e.g. `schedule every weekday at 8:00 send me the morning digest`, using the digest
Skill. To hold it to a source for every item, fresh news only and a confidence for each claim, and to be warned
of tomorrow's flights and early starts, add the Skill in `docs/skills/brief/` on the Skills page, and name it in
the Schedule's words ("… of the last 24 hours, using the digest and brief skills").

Watches tell you, or start a Task, when something new appears in your mail, GitHub or calendar. Say it in
any chat: `watch mail from:dana@x.com subject:invoice then summarise it and tell me the amount`, `watch github
review_requested owner/repo then tell me` or `watch calendar "interview" then tell me` (a name in quotes may
come first). It waits for your approval in the Inbox; `watches` lists them, and `watch pause|resume|delete N`
or the Watches page changes one. qbot checks each every 30 minutes itself, with no model: mail through a
Gmail connection with `search_threads` On, events through a Calendar connection with `list_events` On
(Settings → Connections), GitHub through its notifications token (Settings → GitHub). The first check only
records what's there; then each new item fires once, as a chat of its own, answered where you asked for the
watch. At most 20 watches and 10 firings a watch a day; one whose check fails 10 times in a row pauses itself.

Gmail asks you itself before qbot sends mail to anyone else: after you approve the mail in qbot, Gmail's own
question appears in the same places, with its own choices, and the mail goes once you pick one. Where Gmail
offers "Always allow", picking it leaves only qbot's approval next time.

When a connection's lookup asks for your approval in Slack, **Always allow** approves it and sets that tool to
On, so it isn't asked again; Settings → Connections sets it back to Ask. Tools that change or send something
have no such button.

Ask qbot about trains in Israel in any chat, in English or Hebrew: "when is the next train from Tel Aviv to
Haifa?", "which train gets me to Jerusalem by 9:00 tomorrow?". There is nothing to set up. The times are
Israel Railways' timetable and announcements, not live delays, and come from the API behind its website, which
may change without notice; qbot then says it couldn't look. Once a chat has read something private, such as
your calendar, qbot asks the railway nothing: start a new one.

Skills live in `~/.local/share/qbot/skills/` (one folder each), added on the Skills page (a folder, a
SKILL.md, or a zip of one Skill) or with **Save as skill** under an answer, which waits for your approval in
the Inbox. qbot has no shell, so an upload's script files are left out, and the review says which. Don't edit
Skills there: one whose files change on disk is left out until you add it again. For a newer version of a Skill,
remove the old one on the Skills page first.

For a braindump, add the Skill in `docs/skills/braindump/` on the Skills page, then send qbot everything on your
mind in one message. It adds the to-dos and proposes the Notes and Facts in the Inbox: all the Notes together,
saved with one tap. List items are added once you have decided on those.

Moving from software-factory's Assistant: follow `docs/cutover.md`. `make import-from-software-factory`
(`DRY_RUN=1` first) copies its Notes, Lists, Facts, Memory, to-dos, Schedules, Watches, MCP connections and
Assistant skills, read-only and once; no secret comes, and its Schedules and Watches arrive paused.

Data lives in `~/.local/share/qbot/qbot.db` (override with `QBOT_DATA_DIR`). Secrets you paste in Settings →
Secrets go to the Keychain under the service `qbot`, and are never shown again.

To talk to qbot from your phone, make a Telegram bot: in Telegram, send `/newbot` to @BotFather and paste the
token it gives you in Settings → Telegram (it goes to the Keychain as `telegram-bot`). Then **Make a pairing
code** and send `/pair <code>` to your bot within 10 minutes: from then on it answers only you, in your private
chat with it (your Telegram user id is kept as `telegram-owner-user-id`). Each message is a question; a reply
to an answer, or a message within 30 minutes of the last, carries on the same chat, and `/new` starts a fresh
one. Proposals, Skill offers, to-dos and Lists come with buttons; `/help` lists the commands. Telegram keeps
the messages on its servers, so don't send it what you wouldn't put there.

To ask qbot from Slack, give it its own Slack app: Settings → Slack shows a manifest to create it from (it
connects out over Socket Mode, so nothing on the Mac is reachable from outside), then takes the app's two
tokens, a Bot User OAuth Token (`xoxb-`) and an App-Level Token with `connections:write` (`xapp-`). Both are
checked with Slack and go to the Keychain as `slack-bot-token` and `slack-app-token`. Then **Make a claim
code** and DM the app `claim <code>` within 10 minutes: from then on it answers only you, in a DM or when you
mention it in a channel. A message starts a Task, answered in its thread, with a "working on it" message
edited as it goes and removed once the answer is there; a reply in the thread carries on the same chat, and
there Slack's own "is working on it…" line shows instead. `note`, `todo`/`todos`, `list`/`lists`,
`remember`/`facts`, `schedule`/`schedules` and `save as skill` answer with no model; Proposals, Skill offers
and Lists come with buttons, and each to-do with a menu. What a command shows you is sent to your DM, even when asked in a channel.
A schedule or watch asked for in Slack is approved with buttons in your DM, and answers where you asked.

Day words in to-dos ("todo call the bank friday") are read in this Mac's time zone. To use another, set
`QBOT_TIME_ZONE` to an IANA name such as `Europe/London`.

Lists are Notes with items, on the Notes page or in any chat with no model: `list groceries: milk, eggs`,
`list phones: kobi: 054…` (a `key: value` entry; the same key again changes its value), `list groceries`,
`list phones kobi`, `lists`, `list groceries remove eggs`, `list clear groceries` (the ticked ones) and
`list delete groceries` (asks Delete or Keep). qbot may add items, tagged as its own; it changes a value
only once you approve it in the Inbox, ticks or unticks items when you say so ("I bought milk"), and
never removes or deletes. At most 50 lists, 200 items a list, 200 characters an item, 40 a key or name.
