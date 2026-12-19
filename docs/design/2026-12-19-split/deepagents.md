# LangChain deepagents (Python): research notes, December 2026

Researched 2026-12-19 from primary sources only:

- the GitHub repo [langchain-ai/deepagents](https://github.com/langchain-ai/deepagents) at `main` commit `7c331f6` (2026-12-18): README, `libs/deepagents` source, CHANGELOG, THREAT_MODEL, and `libs/talon`
- the official docs, read from their source repo [langchain-ai/docs](https://github.com/langchain-ai/docs) (`src/oss/deepagents/*`, `src/oss/langchain/*`, `src/oss/langgraph/*`)
- GitHub issues, and PyPI/npm metadata

Nothing was installed.

Doc URLs follow the pattern `https://docs.langchain.com/oss/python/deepagents/<page>`.

Purpose: to compare deepagents with our assistant. Ours is built on the Claude Agent SDK (TypeScript) and has these properties:

- It runs in a Docker trust zone with no secrets.
- A gateway outside the container holds the tokens and proxies only allowed calls.
- After a private read, any MCP tool that could exfiltrate data is closed for the rest of the task.
- Every write is a proposal that the owner approves.
- It supports both Claude and Ollama.

---

## 1. Version, license, maturity, cadence, dependencies

| Item | Fact | Source |
|---|---|---|
| Latest version | `deepagents==0.7.53`, released 2026-12-14 (GitHub release and PyPI agree) | [release](https://github.com/langchain-ai/deepagents/releases/tag/deepagents%3D%3D0.7.53), [PyPI](https://pypi.org/project/deepagents/) |
| License | MIT | [LICENSE](https://github.com/langchain-ai/deepagents/blob/main/libs/deepagents/LICENSE) |
| Maturity | Still 0.x. The PyPI classifier is `Development Status :: 4 - Beta`, but the README calls it "production-ready". `model=None` is deprecated "until `deepagents==1.0.0`", so 1.0 is planned but not yet out. Some parts are explicitly beta or experimental: forked subagents (`mode="fork"`), `langchain.mcp`, skill `allowed_tools`, Talon. | [pyproject](https://github.com/langchain-ai/deepagents/blob/main/libs/deepagents/pyproject.toml), [graph.py](https://github.com/langchain-ai/deepagents/blob/main/libs/deepagents/deepagents/graph.py) |
| Repo | Created 2025-07-27. About 32k stars. A monorepo containing `deepagents` (SDK), `code` (`deepagents-code`, the `dcode` TUI), `acp`, `evals`, `talon`, and `partners` (Daytona, Modal, Runloop, Vercel, QuickJS). About 250 open issues and PRs. | [libs/README](https://github.com/langchain-ai/deepagents/blob/main/libs/README.md) |
| Release cadence | Very fast: 165 PyPI releases since 0.0.1 (2025-07-29). There were 38 in the last 90 days, and 10 in Dec 1–14 alone (0.7.44 → 0.7.53). Releases are automated with release-please. Breaking changes do land in minor versions: 0.7.0 (2026-07-29) removed the todo list by default, changed backend defaults, and more. | [CHANGELOG](https://github.com/langchain-ai/deepagents/blob/main/libs/deepagents/CHANGELOG.md) |
| Python | `>=3.11,<4.0`. Classifiers list 3.11–3.14. | pyproject |
| Core deps | `langchain>=1.7.0,<2`, `langchain-core>=1.9.5,<2`, `langgraph>=1.3.4,<2`, `langchain-anthropic>=1.9.1,<2`, `langchain-google-genai>=4.4.3,<5`, `langsmith>=0.17.0`, `packaging`, `wcmatch`. Extras: `aws` (langchain-aws), `quickjs`, `video`. Note that the Anthropic and Google integrations are hard dependencies, and Ollama is **not** one. | pyproject |
| Current upstream versions (PyPI, today) | langchain 1.7.0, langgraph 1.3.5, langchain-anthropic 1.9.1, langchain-ollama 1.2.0, deepagents-code 0.2.27 | PyPI |
| TypeScript sibling | [deepagentsjs](https://github.com/langchain-ai/deepagentsjs) (npm `deepagents` 1.17.3, MIT, actively maintained). This matters because our assistant is TypeScript. | npm, GitHub |

How the layers relate (from the README FAQ):

- LangGraph is the runtime.
- LangChain `create_agent` is a minimal harness on top of LangGraph.
- deepagents is an opinionated harness on top of `create_agent` that adds the filesystem, subagents, context management, and skills.

The README states its acknowledgement directly: "Inspired by Claude Code".

---

## 2. API

### `create_deep_agent` signature (0.7.53)

Source: [graph.py](https://github.com/langchain-ai/deepagents/blob/main/libs/deepagents/deepagents/graph.py)

```python
create_deep_agent(
    model: str | BaseChatModel | None = None,     # None is deprecated (falls back to claude-sonnet-4-6); "provider:model" or an instance
    tools: Sequence[BaseTool | Callable | dict] | None = None,   # additive to the built-ins
    *,
    system_prompt: str | SystemMessage | None = None,  # a SystemMessage keeps cache_control blocks
    middleware: Sequence[AgentMiddleware] = (),
    subagents: Sequence[SubAgent | CompiledSubAgent | AsyncSubAgent] | None = None,
    skills: list[str] | None = None,              # skill source dirs (backend paths)
    memory: list[str] | None = None,              # AGENTS.md paths loaded into the system prompt
    permissions: list[FilesystemPermission] | None = None,
    backend: BackendProtocol | None = None,       # default StateBackend()
    interrupt_on: dict[str, bool | InterruptOnConfig] | None = None,
    response_format=None, state_schema=None, context_schema=None,
    checkpointer: Checkpointer | None = None,
    store: BaseStore | None = None,
    debug=False, name=None, cache=None,
) -> CompiledStateGraph
```

It returns an ordinary LangGraph `CompiledStateGraph`. That gives `invoke`/`ainvoke`, `stream`/`astream`, `get_state`, `Command(resume=...)`, and so on.

### Built-in tools

- **Filesystem**: `ls`, `read_file`, `write_file`, `edit_file`, `delete`, `glob`, `grep`. `delete` (recursive) and the create-or-overwrite behaviour of `write_file` both arrived in 0.7.0.
- **`execute`**: offered only when the backend implements `SandboxBackendProtocol`. Otherwise middleware filters it out.
- **`task`**: delegates to a synchronous subagent. A default `general-purpose` subagent is auto-added unless the harness profile disables it.
- **Async subagent tools**: launch, check, update, cancel, and list tasks. These appear only when `AsyncSubAgent`s, which are remote LangGraph/Agent-Protocol graphs, are configured.
- **Restricting tools**: you can allowlist which built-ins exist with `FilesystemMiddleware(tools=[...])`, using the `FsToolName` literal. `read_file` is mandatory.
- **Planning (`write_todos`) is no longer on by default.** 0.7.0 breaking change: "`create_deep_agent` no longer includes `TodoListMiddleware` by default… Pass `middleware=[TodoListMiddleware()]` to restore". ([CHANGELOG 0.7.0](https://github.com/langchain-ai/deepagents/blob/main/libs/deepagents/CHANGELOG.md), [#4929](https://github.com/langchain-ai/deepagents/issues/4929))
- **Default prompts are lean.** Since 0.7.0 the authored base prompt is empty, and `BASE_AGENT_PROMPT` is deprecated.

### Middleware stack (main agent), in order

From the docstring and assembly code in `graph.py`:

1. `FilesystemMiddleware` (tools, permissions, large-result offload)
2. `SubAgentMiddleware` (the `task` tool), only if any sync subagent exists
3. `_ParentNotifierMiddleware`
4. `SummarizationMiddleware`: deepagents' own version, which offloads evicted history to the backend
5. `PatchToolCallsMiddleware`: repairs dangling tool calls after a cancel or interrupt
6. `AsyncSubAgentMiddleware`, if async subagents are configured
7. **User `middleware=` goes here.** A user middleware whose `.name` matches a default replaces it in place.
8. Harness-profile `extra_middleware`
9. `SkillsMiddleware`, if `skills=` is set
10. `AnthropicPromptCachingMiddleware`. This is unconditional; it is lazily imported and a no-op for non-Anthropic models.
11. `BedrockPromptCachingMiddleware` / `FireworksPromptCachingMiddleware`, when those packages are installed
12. `MemoryMiddleware`, if `memory=` is set
13. `HumanInTheLoopMiddleware`, if `interrupt_on` is set or any permission has `mode="interrupt"`
14. `UnsupportedContentMiddleware`: scrubs multimodal blocks the model can't take
15. `ModelRefusalMiddleware`
16. `_ToolExclusionMiddleware`, if the profile has `excluded_tools`

Other exported middleware: `RubricMiddleware` (grader loop), `SummarizationToolMiddleware` (a summarize-on-demand tool), and `AsyncSubAgentMiddleware`.

From LangChain, usable with deepagents ([built-in middleware](https://docs.langchain.com/oss/python/langchain/middleware/built-in)):

- `TodoListMiddleware`
- `ModelRetry`, `ToolRetry`, `ToolError`, `ModelFallback`
- `ModelCallLimit`, `ToolCallLimit`
- `PIIMiddleware`
- `LLMToolSelector`, tool search, `ContextEditing`
- `AutoModeMiddleware` (beta): a classifier blocks risky tool calls
- Shell tool, file search, LLM tool emulator

**Harness and provider profiles** (`HarnessProfile`, `ProviderProfile`, and `register_*`) apply per-model tweaks: prompt suffixes, excluded tools or middleware, and tool-description overrides. Built-in profiles exist for Claude Opus 4.7, Sonnet 4.6, Haiku 4.5, GPT, Codex, Nemotron, Kimi, and OpenRouter. ([profiles doc](https://docs.langchain.com/oss/python/deepagents/profiles))

### Backends (filesystem)

Sources: [backends doc](https://docs.langchain.com/oss/python/deepagents/backends) and `deepagents/backends/`.

| Backend | What it is | Notes |
|---|---|---|
| `StateBackend` (default) | Files live in LangGraph agent state (per thread) | Persists only through the checkpointer. No `execute`. |
| `FilesystemBackend(root_dir, virtual_mode=True)` | Real local disk | `virtual_mode=True` has been the default since 0.7.0: paths are anchored under `root_dir` and `..` is rejected. The threat model says this exists for routing and is "not a security boundary". |
| `LocalShellBackend` | `FilesystemBackend` plus `execute` through `subprocess.run(shell=True)` on the host | Docstring: "NO sandboxing or isolation". Defaults: `timeout=120`, `max_output_bytes=100_000`, `inherit_env=False`. The shell ignores `virtual_mode`. |
| `StoreBackend(namespace=..., store=...)` | Files in a LangGraph `BaseStore`, so they persist across threads | Long-term memory. `namespace` is required since 0.7.0. |
| `ContextHubBackend("owner/name")` | Files in a LangSmith Hub repo | Requires LangSmith |
| `CompositeBackend` | Routes path prefixes to backends, for example `/memories/` → `StoreBackend` and everything else → `StateBackend` or a sandbox | The usual long-term-memory setup |
| `BaseSandbox` subclasses | Remote `execute` plus file operations implemented with shell commands | `LangSmithSandbox` is in core. Partner packages: `langchain-daytona`, `langchain-modal`, `langchain-runloop`, `langchain-vercel-sandbox`. Docs also list AWS, Databricks, and "mxc"; dcode adds `agentcore` and `openshell`. |
| `langchain-quickjs` `CodeInterpreterMiddleware` | An in-process sandboxed JavaScript REPL (QuickJS through PyO3) with programmatic tool calling | [partners/quickjs](https://github.com/langchain-ai/deepagents/tree/main/libs/partners/quickjs) |

There is **no Docker or local-container sandbox backend in core**. Open feature requests: [#5428 `SANDBOX_TYPE=docker`](https://github.com/langchain-ai/deepagents/issues/5428), [#2882 native local sandbox](https://github.com/langchain-ai/deepagents/issues/2882), and [#3796 Landlock shell](https://github.com/langchain-ai/deepagents/issues/3796).

**Permissions** ([doc](https://docs.langchain.com/oss/python/deepagents/permissions)): `FilesystemPermission(operations=["read"|"write"], paths=[globs], mode="allow"|"deny"|"interrupt")`.

- Rules are first-match-wins, and the default is **allow**.
- Rules apply only to the built-in filesystem tools, not to `execute` and not to direct backend calls.
- Subagents inherit the parent's rules unless they set their own.

### Long-term memory

[Memory doc](https://docs.langchain.com/oss/python/deepagents/memory)

- `memory=["/memories/AGENTS.md"]`: `MemoryMiddleware` injects the file into the system prompt. The agent updates it with `edit_file`.
- Durability comes from routing `/memories/` to a `StoreBackend` through a `CompositeBackend`. The store can be a LangGraph `InMemoryStore`, `PostgresStore`, and so on.
- Patterns are documented for agent-scoped and user-scoped memory (namespace factory), episodic memory, org-level read-only memory, and background consolidation.
- Memory content is trusted verbatim. There is no size cap on memory files (threat model T1, T5).

### Skills

Yes, it loads `SKILL.md` skills. Sources: [skills doc](https://docs.langchain.com/oss/python/deepagents/skills), [skills.py](https://github.com/langchain-ai/deepagents/blob/main/libs/deepagents/deepagents/middleware/skills.py).

- `SkillsMiddleware` "implements Anthropic's agent skills pattern with progressive disclosure". Each skill is a directory containing `SKILL.md` with YAML frontmatter: `name` (≤64 chars), `description` (≤1024 chars), plus optional `license`, `compatibility`, `metadata`, and `allowed-tools`.
- Only names and descriptions go into the system prompt. The model `read_file`s the full `SKILL.md` when it needs the skill.
- Sources are backend paths and are layered, with the last source winning. They can point at `~/.claude/skills` and `.claude/skills` directly.
- Skills can expose tools through `metadata.include_tools`. Those tools are disclosed only after the skill is read.
- Other features: skills can be pinned, reloaded (≥0.7.16), and limited to subagents only.
- Writes to skills can be gated by `interrupt_on` or by an `interrupt` permission.
- The YAML is parsed with `yaml.safe_load`, and the file cap is 10 MB.
- Caveat: on a checkpointed thread, skills load once per thread and are not re-scanned ([#5416](https://github.com/langchain-ai/deepagents/issues/5416)).

### MCP

There is no MCP code in `deepagents` itself. You load MCP tools with LangChain and pass them in through `tools=`.

- **Current API** is `langchain.mcp.MCPAdapter`, from `langchain[mcp]>=1.4.0`. It is **beta** and built on FastMCP. It replaces the standalone `langchain-mcp-adapters` package and its `MultiServerMCPClient`; a migration guide exists. ([MCP overview](https://docs.langchain.com/oss/python/langchain/mcp), [migration](https://docs.langchain.com/oss/python/migrate/langchain-mcp-adapters))
- **Transports**: an HTTP(S) URL (Streamable HTTP), a stdio script path, an in-process FastMCP server, an `MCPConfig` dict holding several servers, or a prebuilt `fastmcp.Client`.
- **Auth**: each HTTP server takes `headers` or an auth provider, and OAuth 2.1 is supported. Per-user headers can be passed per call.
- **Not supported**: elicitation is the only server-to-client request that works. Sampling and roots raise errors.
- **HITL** on MCP tools works the same as on any tool (`interrupt_on` by tool name).
- **Known bug**: MCP-prefixed tool names can collide with built-ins ([#4666](https://github.com/langchain-ai/deepagents/issues/4666)).

### Streaming

[Streaming doc](https://docs.langchain.com/oss/python/deepagents/streaming), [event streaming](https://docs.langchain.com/oss/python/deepagents/event-streaming)

- This is standard LangGraph streaming: `stream_mode` can be `messages` (tokens and tool messages), `updates`, `values`, or `custom`, with `version="v2"` StreamParts.
- Pass `subgraphs=True` to get subagent tokens and progress with namespaces.
- Interrupts appear as `__interrupt__` in `updates`.
- There is also a newer "event streaming" API for subagent lifecycle and tool-call events.

### Checkpointing and threads

- Pass any LangGraph checkpointer and use `config={"configurable": {"thread_id": ...}}`.
- Each step is checkpointed, so a crashed or interrupted run resumes from the last checkpoint ([going to production → Durability](https://docs.langchain.com/oss/python/deepagents/going-to-production)).
- **Savers**: `InMemorySaver`, `SqliteSaver`/`AsyncSqliteSaver` (`langgraph-checkpoint-sqlite`, "ideal for experimentation and local workflows"), `PostgresSaver`/`AsyncPostgresSaver` (`langgraph-checkpoint-postgres`), and MongoDB ([checkpointers](https://docs.langchain.com/oss/python/langgraph/checkpointers)).
- History, replay, and time travel are available through `get_state_history`.

### Async

- Everything has `a*` variants: `ainvoke`, `astream`, and `abefore_model`/`awrap_tool_call` in middleware.
- Sync tools run in a thread pool.
- MCP and sandbox setup are async, typically in an async graph factory.
- Backends have async methods. Known gap: `StoreBackend` hangs on async stores for `ls`/`glob`/`grep` ([#6120](https://github.com/langchain-ai/deepagents/issues/6120)).

---

## 3. Models

- **Any LangChain chat model with tool calling** works, given as a `"provider:model"` string (through `init_chat_model`) or as an instance. The docs list suggested models from their eval suite, including Claude Opus 4.6–4.8 ([models doc](https://docs.langchain.com/oss/python/deepagents/models)).
- **Anthropic Claude**: `langchain-anthropic` is a hard dependency.
  - `AnthropicPromptCachingMiddleware` is **always** in the stack and caches automatically.
  - `MemoryMiddleware` adds its own `cache_control` breakpoint.
  - Passing `system_prompt` as a `SystemMessage` keeps your own `cache_control` blocks.
  - Open asks: a simple switch to disable or configure caching ([#8191](https://github.com/langchain-ai/deepagents/issues/8191)), a 1-hour TTL for the memory breakpoint ([#7771](https://github.com/langchain-ai/deepagents/issues/7771)), and keeping the cache prefix across summarization ([#5319](https://github.com/langchain-ai/deepagents/issues/5319)).
  - Bug: after a run stops mid-turn with a pending Anthropic server tool (`web_search`), every later request on that thread fails with HTTP 400 ([#7489](https://github.com/langchain-ai/deepagents/issues/7489)).
- **Ollama**: install `langchain-ollama` separately (it is not a dependency), then use `"ollama:<model>"`. The README FAQ explicitly lists local models through Ollama, vLLM, and llama.cpp. ([Ollama integration](https://docs.langchain.com/oss/python/integrations/chat/ollama))
- **Tool-calling caveats with local models.** Some are documented and some are inferred from source:
  - The model must be one Ollama tags as tool-capable; the docs use `gpt-oss:20b` and `qwen3:4b`.
  - The dcode provider table marks Ollama ❌ for "Model profiles", so deepagents does not know its context window. The summarization fallback is then `trigger=("tokens", 170000)` ([summarization.py `compute_summarization_defaults`](https://github.com/langchain-ai/deepagents/blob/main/libs/deepagents/deepagents/middleware/summarization.py)). That is far above a typical Ollama `num_ctx`, so you must set `num_ctx` (dcode's example uses 16384) and either set a model profile or configure `SummarizationMiddleware` yourself. Otherwise context silently overflows or truncates.
  - The built-in tool schemas (seven filesystem tools plus `task`) add prompt weight, so trim them with `FilesystemMiddleware(tools=[...])` or profile `excluded_tools`.
  - Past issue: the default stack suppressed Gemma reasoning output on Ollama ([#2445](https://github.com/langchain-ai/deepagents/issues/2445), closed).
  - No prompt caching middleware applies to Ollama.

---

## 4. Human-in-the-loop

Sources: [deepagents HITL](https://docs.langchain.com/oss/python/deepagents/human-in-the-loop), [LangChain HITL](https://docs.langchain.com/oss/python/langchain/human-in-the-loop), [LangGraph interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts).

**Configuration**

- Use `interrupt_on={"tool_name": True | False | InterruptOnConfig}`.
- `InterruptOnConfig` takes `allowed_decisions` (a subset of `approve`, `edit`, `reject`, `respond`) and, in Python, a `when` predicate that receives the `ToolCallRequest`. That lets you interrupt only some calls based on their arguments (`langchain>=1.3.3`).
- A `FilesystemPermission(mode="interrupt")` generates `interrupt_on` entries automatically (deepagents ≥0.6.8).

**Mechanics**

1. `HumanInTheLoopMiddleware` checks the model's tool calls before they run.
2. If any need review, it calls LangGraph `interrupt()`. The graph stops and returns `result["__interrupt__"][0].value`, which holds `action_requests` (name and args) and `review_configs`.
3. You resume with `agent.invoke(Command(resume={"decisions": [...]}), config=same_thread_config)`. There is one decision per action, in order:
   - `{"type": "approve"}`
   - `{"type": "edit", "edited_action": {"name": ..., "args": {...}}}`: the name must stay the same and the args must match the schema
   - `{"type": "reject", "message": "..."}`: the message goes back to the model as the tool result
   - `{"type": "respond", "message": ...}`: the human acts as the tool. The docs warn not to use this to deny side-effecting tools, because the model may read it as success.
4. When several interrupts are pending at once, the resume maps interrupt IDs to values.

**Subagents**

- Declarative `SubAgent`s inherit `interrupt_on` unless they override it.
- `CompiledSubAgent` and `AsyncSubAgent` do **not** inherit it.
- Subagent interrupts surface on the parent stream.

**Restart safety**

- A checkpointer is required ("Always use a checkpointer").
- With a persistent one (`SqliteSaver`/`AsyncSqliteSaver`, `AsyncPostgresSaver`, or Mongo), the paused state is in the database. A new process can resume with the same `thread_id` and `Command(resume=...)`. This is standard LangGraph durable execution, and Talon persists `checkpoints.sqlite` "so chat history survives restarts".
- **Gotcha:** on resume, the interrupted *node* re-runs from its start, so any side effects before `interrupt()` repeat and should be idempotent (LangGraph "Rules of interrupts"). For the HITL middleware the tool has not run yet, so this is mostly fine. It does matter for custom tools that call `interrupt()` themselves; see also QuickJS bug [#4833](https://github.com/langchain-ai/deepagents/issues/4833).
- Known bug: a custom `HumanInTheLoopMiddleware` passed in `middleware=` silently drops the `FilesystemPermission` interrupt rules ([#8471](https://github.com/langchain-ai/deepagents/issues/8471)).

---

## 5. Security-relevant facts

### Official stance

The README says: "Deep Agents follows a 'trust the LLM' model. The agent can do anything its tools allow. Enforce boundaries at the tool/sandbox level, not by expecting the model to self-police."

The SDK [THREAT_MODEL.md](https://github.com/langchain-ai/deepagents/blob/main/libs/deepagents/THREAT_MODEL.md) was auto-generated 2026-03-28, so it is partly stale (it predates the 0.7.0 `virtual_mode` change). It says:

- "the library does not provide OS-level process isolation".
- Prompt injection through user-registered tools is **out of scope**.
- Memory and skill files are injected verbatim (T1).
- The subagent `task` description is model-controlled and becomes the subagent's first message (T2).
- `LocalShellBackend` means arbitrary `shell=True` execution (T3), and the shell bypasses `virtual_mode` (T6).
- Async-subagent output is injected verbatim (T8).

### Same process?

**Yes.**

- The model loop, all middleware, and all Python tools (custom tools and MCP adapter clients) run in the one Python process that runs the LangGraph graph.
- The filesystem tools run in-process against the backend:
  - `StateBackend` operates on in-memory state.
  - `FilesystemBackend` touches the host disk directly.
  - `LocalShellBackend` spawns host subprocesses, with env inheritance off by default.
- Only a `BaseSandbox` backend moves `execute` and file operations to a remote environment. The docs call this the "sandbox as tool" pattern: "API keys stay outside the sandbox". The model credentials still live in the agent process.
- The alternative, "agent in sandbox", is documented with "🔴 API keys must live inside the sandbox".

### Defaults

- The default backend is `StateBackend`, which has no `execute` and no host access.
- HITL is off by default.
- Permissions are allow-by-default.
- There is no network policy.
- Sandbox providers are opt-in, are paid or cloud services (LangSmith, Daytona, Modal, Runloop, Vercel, AWS, …), and need their own API keys in the agent process.

### Secrets guidance

[Sandboxes → Security](https://docs.langchain.com/oss/python/deepagents/sandboxes)

> "Never put secrets inside a sandbox."

Two recommended options:

1. Keep secrets in tools that run outside the sandbox.
2. Use a network proxy that injects credentials. The docs say this is "not yet widely available across providers".

They also warn that sandboxes do not stop context injection or network exfiltration.

### Mapping our trust-zone design onto deepagents

These are my conclusions from the APIs above.

**Secrets out of reach.**

- deepagents has no built-in split between the model loop and the tools, and no gateway. To match our model you would run the whole deepagents process inside the no-secrets container.
- You would point `ChatAnthropic` at the gateway (`base_url=` with a dummy key) and `ChatOllama` at a proxied `base_url`.
- MCP would go through `MCPAdapter` HTTP URLs on the gateway. The adapter supports per-server `headers`, so the gateway can inject the real tokens.
- Use only `StateBackend` or `StoreBackend`, or a `FilesystemBackend` on a container-only volume. Do not use `LocalShellBackend`.
- This is the same architecture we already have, so deepagents adds nothing here and does not get in the way.

**"Close exfiltrating tools after a private read".** Implementable with custom middleware ([custom middleware](https://docs.langchain.com/oss/python/langchain/middleware/custom), [dynamic tool selection](https://docs.langchain.com/oss/python/langchain/tools#dynamic-tool-selection)):

- `wrap_tool_call` / `awrap_tool_call`:
  - After a tool tagged "private-read" returns, the middleware returns a `Command` that sets a custom state flag, for example `tainted=True`, declared with `state_schema=`. The flag is checkpointed, so it survives restart and HITL pauses.
  - Before any call to a tool tagged "exfil", if `tainted` is set, it returns an error `ToolMessage` instead of calling the handler. This is hard enforcement, independent of what the model sees.
- `wrap_model_call`: drop the exfil tools from `request.tools` through `request.override(tools=...)` so the model no longer sees them. FilesystemMiddleware already uses this pattern for `execute`.
- An alternative to the hard block is `InterruptOnConfig(when=lambda req: tainted)`, which turns calls into owner approvals instead.
- `before_agent` resets the flag per task. If "task" means "turn", reset it in `before_agent`; if it means "thread", don't.

**Pitfall: subagents.**

- The general-purpose subagent and declarative `SubAgent`s get their **own** middleware stacks.
- Main-agent custom middleware is **not** inherited by the GP subagent unless its `.name` overrides a default slot (`_gp_inheritable` in `graph.py`).
- Subagents inherit the parent's `tools` by default.
- So the taint middleware must be added to every `SubAgent.middleware`, and the default GP subagent must be replaced or disabled (`GeneralPurposeSubagentProfile(enabled=False)` or a custom `"general-purpose"` spec).
- Taint set inside a subagent must propagate back. Subagents can write `state_schema` fields back to the parent, but give the field a reducer such as OR, because parallel `task` calls otherwise raise `InvalidUpdateError`.
- `CompiledSubAgent`s are opaque and must carry their own copy of the middleware.

**Writes as proposals.**

- `interrupt_on` on every writing tool with `allowed_decisions=["approve","reject"]` (plus `edit` if wanted) gives the owner-approval flow natively.
- `FilesystemPermission(mode="interrupt")` covers skill and memory paths.
- With a persistent checkpointer, approvals can wait across restarts.
- An alternative closer to our "proposal" model: tools that only write a proposal record, which a host outside the graph applies after approval. This is what Talon's tool-approval store does at the host level.

**Talon** ([libs/talon](https://github.com/langchain-ai/deepagents/tree/main/libs/talon)) is the closest analogue to our assistant.

What it does:

- It is a local host process with Telegram, WhatsApp, Slack, and Discord adapters, cron schedules, MCP from `~/.deepagents/.mcp.json`, and a SQLite or Postgres checkpointer.
- It has a per-tool approval policy (`tools.json`) and Claude-Code-style hooks (`PreToolUse`/`PostToolUse`) that run on the host.
- Sandboxing is opt-in, and the docs say "does not cover MCP tools". MCP, web tools, and channel media run on the host.

Its README says:

- It is "experimental, alpha… not intended for production".
- It "does not yet implement production-grade security controls such as complete HITL approval policy".
- "These controls are not a sandbox boundary. A shell running as the same UID can bypass the tool API."

---

## 6. Ecosystem

- **deepagents-cli → deepagents-code (`dcode`).** `deepagents-code` was forked from `deepagents-cli` at v0.1.0 (2026-05-12).
  - It is a Textual TUI coding agent like Claude Code. Current version is 0.2.27. Install with `curl -LsSf https://langch.in/dcode | bash`.
  - Features: remote sandboxes (`--sandbox`), approval modes, hooks, MCP tools, memory and skills, and a headless mode ([docs](https://docs.langchain.com/deepagents-code)).
  - The `deepagents-cli` name on PyPI is now 0.3.0 and marked "DEPRECATED: Deployment tooling… Use Managed Deep Agents (`mda`)".
- **UI.** The old [deep-agents-ui](https://github.com/langchain-ai/deep-agents-ui) repo is **archived**, and so is [agent-chat-ui](https://github.com/langchain-ai/agent-chat-ui).
  - The official path is now `@langchain/react` 2.0 `useStream` (React only; the Vue, Svelte, and Angular packages are unmaintained). It talks to an Agent Server, with documented patterns for subagent streams, todo lists, and a sandbox IDE ([frontend overview](https://docs.langchain.com/oss/python/deepagents/frontend/overview)).
  - There is no standalone official chat app.
  - ACP (`libs/acp`) runs a deep agent inside editors such as Zed.
- **LangGraph server / Agent Protocol.**
  - Deploy with `langgraph.json` and `langgraph dev`, which is an in-memory local server "for development and testing".
  - For production the options are LangSmith Agent Server, which provides threads, runs, store, checkpointer, auth, webhooks, cron, and MCP/A2A exposure, or the recommended **LangSmith Managed Agents**, in public beta (Cloud, BYOC, or self-hosted LangSmith ≥0.18) ([going to production](https://docs.langchain.com/oss/python/deepagents/going-to-production)).
  - [Agent Protocol](https://github.com/langchain-ai/agent-protocol) is the framework-agnostic OpenAPI spec (runs, threads, store), and LangGraph Platform implements a superset of it. Async subagents can call any Agent-Protocol server; there are self-hosted example servers.
- **LangSmith.** Optional for running the library, but `langsmith` is a hard pip dependency (used for tracing context, `LangSmithSandbox`, and `ContextHubBackend`).
  - Tracing turns on only when it is configured through env vars.
  - The docs push it strongly for tracing, evals, sandboxes, and deployment.
  - `AsyncSubAgent` auth reads `LANGGRAPH_API_KEY`/`LANGSMITH_API_KEY` from the environment.

---

## 7. Known limitations and open issues relevant to us

1. **Instability.** 0.x with weekly or faster releases and breaking changes in minor versions (0.7.0 removed todos, changed defaults, and removed APIs). You would need to pin exact versions. Python only for this repo (TS is a separate project, deepagentsjs).
2. **No process split or gateway.** Tools, MCP clients, and model calls share one process. Isolation is your job (threat model assumption 5). There is no local Docker sandbox backend ([#5428](https://github.com/langchain-ai/deepagents/issues/5428), [#2882](https://github.com/langchain-ai/deepagents/issues/2882) open).
3. **Prompt injection is out of scope.** Memory, skill, and subagent outputs are injected verbatim. Permissions default to allow, and HITL is opt-in.
4. **Subagents and middleware inheritance.** Custom main-agent middleware doesn't reach the GP subagent, and `CompiledSubAgent`/`AsyncSubAgent` don't inherit `interrupt_on`. Related bugs:
   - parallel subagent edits lost ([#7835](https://github.com/langchain-ai/deepagents/issues/7835))
   - `task` returns preamble text when the final answer is empty ([#8328](https://github.com/langchain-ai/deepagents/issues/8328))
   - dead async subagent stays "running" forever ([#8106](https://github.com/langchain-ai/deepagents/issues/8106))
5. **HITL edge bugs.**
   - Custom HITL middleware drops permission interrupts ([#8471](https://github.com/langchain-ai/deepagents/issues/8471)).
   - `**` deny rules miss dotfiles ([#7541](https://github.com/langchain-ai/deepagents/issues/7541)), which is a security-relevant permission gap.
   - QuickJS interrupt re-execution ([#4833](https://github.com/langchain-ai/deepagents/issues/4833)) and swallowed `GraphInterrupt` ([#4832](https://github.com/langchain-ai/deepagents/issues/4832)).
6. **Checkpointed-thread staleness.** Skills are not re-scanned ([#5416](https://github.com/langchain-ai/deepagents/issues/5416), high priority) and memory goes stale ([#6122](https://github.com/langchain-ai/deepagents/issues/6122)). Skill and memory content is checkpointed at every step ([#6521](https://github.com/langchain-ai/deepagents/issues/6521)).
7. **Anthropic specifics.** Caching is always on with no simple toggle ([#8191](https://github.com/langchain-ai/deepagents/issues/8191)). The thread breaks after an interrupted server-tool call ([#7489](https://github.com/langchain-ai/deepagents/issues/7489)).
8. **Ollama.** No model profile, so the 170k-token summarization fallback applies; you must set `num_ctx` and the profile or thresholds. Ollama is not a bundled dependency.
9. **MCP.** The `langchain.mcp` API is beta and only recently replaced `langchain-mcp-adapters`. Name collisions ([#4666](https://github.com/langchain-ai/deepagents/issues/4666)). Lazy loading of MCP tools per skill is still a request ([#616](https://github.com/langchain-ai/deepagents/issues/616)).
10. **Summarization bugs.** History stored twice ([#8563](https://github.com/langchain-ai/deepagents/issues/8563)). Evicted tool result overwritten by its own stub ([#8391](https://github.com/langchain-ai/deepagents/issues/8391)).
11. **Talon** is alpha and its security controls are self-described as incomplete. MCP runs on the host and is not sandboxed.
