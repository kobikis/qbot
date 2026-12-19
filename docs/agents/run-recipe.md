# Run Recipe

How to boot, health-check and test qbot in a sandbox, so the software-factory can take its tickets. Every
outside service is faked and no secret is needed. Needs uv (it fetches the Python in `.python-version`)
and Node 26 on PATH.

## Boot

```sh
make deps                       # uv sync, npm ci and Playwright's Chromium, from the lockfiles
make web                        # builds the UI into web/dist
export QBOT_STATE="$(mktemp -d)"
uv run --locked uvicorn qbot.app:create_app --factory --host 127.0.0.1 --port 3100 > "$QBOT_STATE/server.log" 2>&1 &
```

The app listens on http://127.0.0.1:3100 (loopback only) and serves the UI and `/api`. `make deps` takes about
a minute from a fresh clone, the UI build a few seconds.

## Seed

None. The app starts empty.

## Health check

```sh
curl -sf http://127.0.0.1:3100/api/health
```

It answers `{"status":"ok"}`. Retry every second for up to 30 seconds after the start command. If it never
answers, read `$QBOT_STATE/server.log`.

## Required secrets

None. Tests and the sandbox use fakes only.

## Test

```sh
QBOT_E2E_PORT=3199 make check
```

ruff, pyright (strict), tsc, pytest, Vitest, then Playwright against its own app on `QBOT_E2E_PORT`, serving
the built UI. Pick a free port when several checkouts run at once.
