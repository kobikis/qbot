# Python backend with a React/Vite UI in one repo, served as one process

The backend is Python (FastAPI) because deepagents and LangGraph are Python-first. The UI is React with TypeScript, built by Vite into static files that FastAPI serves, so a release runs as **one** process on 127.0.0.1. During development, Vite's dev server proxies to FastAPI.

**Why not the alternatives:**
- **Next.js again:** it would be a pass-through server in a second runtime.
- **A Python UI** (Streamlit, NiceGUI): it can't carry live progress, tick buttons, drag-reorder and the Inbox well, and none of software-factory's React components could be reused.

**Cost:** two languages in one repo. Tooling:
- Python: uv, ruff, pyright strict, pytest.
- UI: Vitest, Playwright.
- `make check` runs both, locally and in CI.

The Owner signs in with a passkey (Touch ID), with a one-time recovery code, so qbot needs no OAuth client of its own.

## Amendment (qbot#3): localhost, not 127.0.0.1, in the browser

The app binds 127.0.0.1 only, but the UI is used at **http://localhost:3100**: WebAuthn refuses an IP address as a passkey's relying party, so the passkey is bound to `localhost` and the origin `http://localhost:<port>`. The app sends a browser that opens 127.0.0.1 to localhost. Every request must come from a loopback address with a local host name (`localhost`, `127.0.0.1`, `[::1]`), which also turns away a container calling `host.docker.internal` and DNS rebinding. Every `/api` route but `/api/health` and the login needs a session cookie (HttpOnly, SameSite=Strict, 30 days), and a change sent with another site's `Origin` is refused.
