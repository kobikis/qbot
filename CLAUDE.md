# qbot

## Agent skills

### Issue tracker

Issues and specs live in GitHub Issues (kobikis/qbot), via the gh CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default five roles: needs-triage, needs-info, ready-for-agent, ready-for-human, wontfix. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: root GLOSSARY.md + docs/adr/. See `docs/agents/domain.md`.

## Rules

- **The trust model is the product.** Read `docs/adr/0001`–`0004` before touching the agent, the gateway, tools, MCP or approvals.
  - The agent container never gets a secret or a mount of Owner data.
  - Everything the model writes is parsed strictly, capped and shown as plain text.
  - Nothing the model proposes takes effect without the Owner.
- **Never put secrets in the repo, an env file, a log line or a test.** Secrets live in the macOS Keychain. Never run `security` against the Keychain from an agent, and never print a token value.
- **Default tests use fakes only:** a scripted chat model, and fake Slack, Telegram, GitHub, MCP and Ollama. Contract tests against real services are opt-in and run by the Owner.
- **Exact pins** for deepagents, langchain and langgraph (ADR-0003). Upgrade them only in a ticket of their own.
- **Run `make check` before every PR.** It covers ruff, pyright, pytest, Vitest and Playwright.
- **Commit with explicit paths.** Never `git add -A`.
- **main is protected.** PRs merge only when the Owner says "merge".
