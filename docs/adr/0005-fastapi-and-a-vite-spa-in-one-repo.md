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
