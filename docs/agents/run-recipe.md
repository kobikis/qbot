# Run Recipe

How to boot, health-check and test qbot in a sandbox, so the software-factory can take its tickets. Every
outside service is faked and no secret is needed. Needs uv (it fetches the Python in `.python-version`)
and Node 26 on PATH.

## Boot

```sh
make deps                       # uv sync, npm ci and Playwright's Chromium, from the lockfiles
make web                        # builds the UI into web/dist
export QBOT_STATE="$(mktemp -d)"
QBOT_DATA_DIR="$QBOT_STATE/data" uv run --locked uvicorn e2e_app:create_e2e_app --factory --app-dir tests \
  --host 127.0.0.1 --port 3100 > "$QBOT_STATE/server.log" 2>&1 &
```

This is the e2e app (`tests/e2e_app.py`): the real app with an empty data dir under `QBOT_DATA_DIR`, secrets
in memory (never the Keychain), and the agent in-process on a scripted fake model (no Docker, no Claude). A
question with `[through the gateway]` in it runs on the agent's real Claude or Ollama client instead, through
the gateway to a fake Anthropic and a fake Ollama in the same process (Settings → Model picks which; any
loopback Ollama address reaches the fake). GitHub is a fake too (`tests/support/fake_github.py`): Settings →
GitHub takes any token shaped `github_pat_…` (`ghp_…` with "notifications" in it for the notifications
token), and "look up github: <query>" asks it. Never boot `qbot.app` itself in a sandbox: its secrets go to the Keychain and its
data to `~/.local/share/qbot`. It listens on 127.0.0.1:3100 only; open the UI at http://localhost:3100
(passkeys need a domain name, and the app sends 127.0.0.1 there). `make deps` takes about a minute from a
fresh clone, the UI build a few seconds.

## Seed

None. The app starts empty, with no Owner: the first visit registers a passkey. Every `/api` route but
`/api/health` and the login (`/api/auth/*`) answers 401 until then. Playwright signs in with Chromium's
virtual authenticator (see `web/e2e/passkey.spec.ts`).

## Health check

```sh
curl -sf http://127.0.0.1:3100/api/health
```

It answers `{"status":"ok"}`. Retry every second for up to 30 seconds after the start command. If it never
answers, read `$QBOT_STATE/server.log`.

## Required secrets

None. Tests and the sandbox use fakes only: secrets go to an in-memory store.

## Test

```sh
QBOT_E2E_PORT=3199 make check
```

ruff, pyright (strict), tsc, pytest, Vitest, then Playwright against its own app on `QBOT_E2E_PORT`, serving
the built UI. Pick a free port when several checkouts run at once.

The agent's image needs Docker, so `make check` never builds or runs it. Where Docker is available (CI's
`agent-image` job, or the Owner's Mac):

```sh
make agent-image   # builds qbot-agent from docker/agent.Dockerfile, labelled with its code hash
make agent-smoke   # one Task in that image, locked down, through the gateway, against a fake model server
```
