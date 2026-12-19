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
| **UI** | React + TypeScript (Vite), served by the app on `127.0.0.1:3100`, signed in with a passkey |

Why it's shaped this way: `docs/adr/`. The words it uses: `GLOSSARY.md`.

## Develop

You need [uv](https://docs.astral.sh/uv/) and Node 26.

```sh
make deps    # Python and UI dependencies, from the lockfiles
make dev     # FastAPI with reload, plus Vite with hot reload proxying /api to it
make check   # ruff, pyright, tsc, pytest, Vitest and Playwright: run before every PR
```

`make help` lists every target.
