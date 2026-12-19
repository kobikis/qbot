# The agent runs in a container that holds no secrets and no data

qbot is two parts:
- **The qbot app:** a trusted Python process on the Mac. It runs the UI, Slack, Telegram, schedules, watches, the Inbox and the database, and it holds every secret in the macOS Keychain.
- **The qbot agent:** deepagents plus qbot's tools, in a Docker container. The container holds no token and no Owner data. Its only route out is the **gateway**, a port of the app that only the agent's Docker network reaches. The gateway adds the credentials to each allowed call: the model, MCP servers, GitHub, web pages.

**Why:** the agent reads text strangers write (mail, web pages, issues, MCP results), and no model reliably tells data from instructions. That makes the agent the place a prompt injection acts, so we assume it can be taken over at any moment. Private data plus untrusted content plus a way out is the "lethal trifecta" (Simon Willison). The split means a hijacked agent has no token to steal and no route out except what the gateway already allows. deepagents itself runs the model, tools and MCP clients in one process and "trusts the LLM". Its docs recommend keeping tokens in a proxy outside, which is this gateway.

## Considered options
- **One process holding the tokens:** simpler, but any tool or library bug could leak a token to whoever wrote the last email.
- **A separate gateway process:** as in software-factory's Assistant (its ADR-0004). It's folded into the app here, because both are trusted and one less process is one less thing to keep alive.

## Consequences
- **Two moving parts:** Docker Desktop must run, and the agent image is rebuilt on each release. The image carries a label with its code hash, so a stale image is detected.
- **A dead container loses nothing.** Tasks queue and resume (ADR-0002).
- **No shell or code execution in the agent.** If one is added later, the container is its sandbox, and its network needs its own rule.

Origin: software-factory ADR-0004 and its amendments (gateway, container), and the grilling record in `docs/design/2026-12-19-split/`.
