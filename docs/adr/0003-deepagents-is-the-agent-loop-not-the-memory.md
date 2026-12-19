# deepagents is the agent loop, not qbot's memory or safety

qbot's agent is built with LangChain **deepagents**, pinned to an exact version together with langchain and langgraph. An upgrade is its own ticket with the full test suite.

**From deepagents, qbot uses:**
- the loop;
- the Plan (TodoListMiddleware, which is off by default since 0.7);
- Subagents;
- Skills;
- summarisation, of a long Conversation (one deepagents thread per Conversation). The app tells the agent the model's context, at most 200k tokens since a longer Claude call costs more per token, and deepagents summarises the older turns at 85% of it;
- `interrupt_on` as the **only** approval mechanism;
- the checkpointer;
- the StateBackend as per-Conversation scratch space, where large tool results are offloaded too.

**qbot does NOT use:**
- **MemoryMiddleware.** It lets the model write its own memory file, which is pasted verbatim and uncapped into every later prompt. That's a way for one injected email to plant a lasting instruction. It also goes stale on checkpointed threads (deepagents #6122). qbot's Facts are written by the Owner, and the agent can only propose one. Memory recall is qbot's own search over past Tasks.
- **The Filesystem and shell backends**, so the model never writes the real disk or runs a program.
- **A custom HumanInTheLoopMiddleware**, which silently drops file-permission interrupt rules (#8471).

**Workarounds qbot carries:**
- SkillsMiddleware is subclassed to rescan Skills on every run, until #5416 is fixed.
- The private-read middleware (ADR-0004) is added to every Subagent, and deepagents' default general-purpose Subagent is replaced, because Subagents don't inherit the main agent's middleware.

Why: deepagents saves writing a loop, planning, Subagents and approvals, but it treats prompt injection as out of scope and is 0.x beta with frequent releases. The research is in `docs/design/2026-12-19-split/deepagents.md`.
