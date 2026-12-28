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
- **MemoryMiddleware.** It lets the model write its own memory file, which is pasted verbatim and uncapped into every later prompt. That's a way for one injected email to plant a lasting instruction. It also goes stale on checkpointed threads (deepagents #6122). qbot's Facts are written by the Owner, and the agent can only propose one, or a change to one. Memory recall is qbot's own search over past Tasks.
- **The Filesystem and shell backends**, so the model never writes the real disk or runs a program.
- **A custom HumanInTheLoopMiddleware**, which silently drops file-permission interrupt rules (#8471).

**Workarounds qbot carries:**
- SkillsMiddleware is subclassed to rescan Skills on every run, until #5416 is fixed.
- The private-read middleware (ADR-0004), the Skills and the Facts are added to every Subagent, and deepagents' default general-purpose Subagent is replaced by qbot's own, because Subagents don't inherit the main agent's middleware.

Why: deepagents saves writing a loop, planning, Subagents and approvals, but it treats prompt injection as out of scope and is 0.x beta with frequent releases. The research is in `docs/design/2026-12-19-split/deepagents.md`.

## Amendment (qbot#8): how an approval is enforced

`interrupt_on` pauses the agent; it doesn't by itself stop an untrusted agent. So:
- a gateway tool marked for approval (`GatewayTool.proposal`) is listed to the agent with `approval: true`, and the agent puts it in `interrupt_on` with only `approve` and `reject` (no edits, no answering for the tool). deepagents' own HumanInTheLoopMiddleware pauses before each call, in batched mode;
- the agent reports the paused calls; the app checks each against the tool's strict input and words it with the tool's `describe` as a Proposal in the Inbox. A call it can't put to the Owner (no such tool, bad arguments, more than 5 Proposals in one Task) is rejected with words for the model and never shown;
- Approve or Reject resumes the checkpointed thread with the decisions, in a new run, after a restart too;
- **the gateway runs a marked tool only for a call matching an approved Proposal of the same Task and thread (tool and canonical arguments; a later Task of the Conversation can't use it), and only once** (a run that fails doesn't use the approval up). An agent that skips the pause, edits the call, or a Subagent without `interrupt_on`, gets a refusal.

## Amendment (qbot#11): how Facts reach a Task

The Facts are added by qbot's own small agent middleware (`qbot.agent.facts.FactsMiddleware`), not MemoryMiddleware. At the start of every run the agent asks the gateway for the Facts section (`POST /facts`, written by the app, `qbot.facts.prompt`) and the middleware appends it to the system prompt on each model call. Nothing of it is kept in the thread's state, so an edit shows in the next Task of a Conversation, and in a paused Task once it carries on. It is the last middleware the agent passes to `create_deep_agent`, so the Facts end the system prompt after deepagents' own sections; deepagents puts its SkillsMiddleware after caller middleware, so whoever adds Skills keeps the Facts last (`tests/test_facts_in_tasks.py` checks the prompt ends with them).

## Amendment (qbot#15): how Skills reach the agent

The container mounts no Owner data (ADR-0001, ADR-0002), so SkillsMiddleware can't read a Skills folder. Instead:
- the Skills' files live in the data dir's `skills/<name>/`, each Skill fixed at its content hash; a Skill whose files no longer match is left out;
- at the start of each run the agent asks the gateway for the enabled Skills (`/skills/list`: names, descriptions and file lists, no contents) and routes `/skills/` in its CompositeBackend to a read-only backend over them, beside the StateBackend scratch space;
- SkillsMiddleware lists them from their front matter; a `read_file` of a Skill's file fetches it from the gateway (`/skills/read`), which records that the Task used that Skill. Writes under `/skills/` are refused;
- the subclass (`RescanningSkillsMiddleware`) clears the cached list before each run, so a Skill enabled mid-Conversation is seen on the next turn (#5416). It has a name of its own, not the stock "SkillsMiddleware": create_deep_agent would put a middleware of that name after every caller middleware, after the Facts, which end the system prompt. So it sits before FactsMiddleware in the list, deepagents adds no SkillsMiddleware of its own, and the default general-purpose Subagent has no Skills (#14 replaces that Subagent; it can add them).

Skills are instructions only: the library refuses any file that would run (a script, a shebang, a SKILL.md that runs shell on load or declares hooks) and any Markdown code block that looks like a script, since qbot has no shell.

Changed 2026-12-24 (qbot#102): in an upload the Owner reviews on the Skills page, script files are **left out** instead of refusing the whole Skill, and the review names them before Add. Many published Skills carry a helper script beside instructions that are useful alone. Nothing runnable is stored, so the agent still can't be handed any: the prompt tells it never to run what a Skill mentions, and it has no shell. A SKILL.md that would run something itself, and a Markdown script block, are still refused. So is any script where no one reviews the files (the import from software-factory).

## Amendment (qbot#19): Proposals the app makes from the Owner's own words

`interrupt_on` stays the only way the **agent** gets anything approved. A watch asked for in chat (`watch mail … then …`) is different: the app reads the Owner's words itself, with no model, and opens an app-made Proposal (`app_proposals`, `qbot.inbox.store.AppProposalKind`) with no Task behind it. The Inbox lists it beside the agent's; Approve or Reject calls the area's `decided` hook in the same transaction, and Telegram's buttons work on it as on any Proposal. Nothing the agent says or reads can open one: only a chat command does.

Changed 2026-12-26 (qbot#153): **a Schedule asked for in chat is one too.** It used to wait on the Schedules page with an Approve of its own, so one typed on a phone couldn't be approved there. Now there is one way to approve anything: a Proposal. Slack shows an app-made Proposal with its buttons where the command's reply goes: the Owner's DM when it was typed in a channel, since others read there. A one-off whose time has passed is refused with the reason and its Proposal goes on waiting until the Owner rejects it; qbot never picks a new time.

## Amendment (qbot#55): the Owner may edit a Proposal before approving

`interrupt_on` still offers the agent only `approve` and `reject`: deepagents' `edit` decision isn't used, so the model never sees or answers for an edit. Instead a Proposal kind may name one text field of its tool's input as editable (`Editable(field=, label=)`, a capped `str`) and offer a second approve button (`second=`):
- the Inbox keeps the agent's arguments as proposed, and with the decision the button pressed and the Owner's text, which must pass the tool's strict input and caps when they decide (past the cap it is refused in words, and nothing is decided or run);
- the agent resumes with a plain approve and calls the tool as it proposed it; the gateway matches that call to the approval as before, then runs the tool with the Owner's text in that field, and tells the tool which button and both texts (`ToolContext.approved`);
- editing is the web Inbox's only (`/inbox/<id>`, a page for each Proposal). Telegram and Slack show the agent's text as it is, with both buttons.

## Amendment (qbot#80): the model searches for an MCP connection's tools

Every tool the agent binds is sent, whole, with every model call. An MCP connection may have a hundred tools, and with five connections a Task started by writing about 160,000 tokens of tool definitions before it did anything. So a gateway tool may be `searchable` (`GatewayTool.searchable`, in `/tools/list`). Every MCP connection's On and Ask tools are; qbot's own tools, the Browser's and deepagents' are not.
- The agent binds every tool as before, so the ToolNode can run any of them. It adds LangChain's `ToolSearchMiddleware` (`qbot.agent.tool_search`, `loading="bind"`, client-side BM25, in the pinned langchain), which takes the searchable tools out of each model call until a `tool_search` finds them. A found tool is then an ordinary tool for the rest of the Conversation. Client-side search works on Claude and on Ollama alike; provider-native search would tie qbot to one provider's beta.
- `tool_search`'s description names every searchable tool, about 10 tokens each, so the model knows what there is and can search by exact name.
- The description and each result say which tools wait for the Owner's approval, and list them last. Where some of the 5 best matches wait, the search also loads the next best that don't, one for each and at most 3, so a tool that can run now isn't crowded out: a scheduled run once stopped at an Ask tool while an On tool of the same connection could have done the job. A match is never left out for waiting, and a search by exact name keeps that tool first and adds nothing. A Schedule's run is also told to prefer the tools that need no approval (`qbot.schedules.task_prompt`). This only shapes what the model picks: which calls wait is still the Owner's switch, held by the gateway.
- The search never finds what is closed after a private read (ADR-0004): its retriever leaves closed tools out, and a closed tool stays out of sight until found, like any searchable tool. Hiding a tool was never the control: the gateway refuses a closed call, and an Ask tool's call still pauses at `interrupt_on`.
- A call to a searchable tool the model hasn't loaded, named from the description with guessed arguments, becomes a `tool_search` for that exact name (qbot#82). Nothing runs and no approval is asked for it, and the model sees the tool's arguments on its next turn.
- qbot's Subagent has its own search over the same tools.
- Adding a found tool changes the tool list, so that one call misses the prompt cache. It rewrites only the now-small start of the prompt.

## Amendment (qbot#116): the agent may ask the Owner a question

`interrupt_on` also carries Questions. `ask_owner` is a gateway tool marked for approval whose Proposal kind takes an answer (`ProposalKind.answer_max`), so the pause, the checkpointed wait, the restart and the resume are the ones approvals already have. deepagents' `respond` decision isn't used: the agent still gets only `approve` or `reject`.
- Answering is approving the call with the Owner's text. The agent resumes with a plain approve and calls the tool, and the gateway hands back the answer (`ToolContext.approved.owner_text`). The tool's input has no field for an answer, so the agent can neither suggest one in the Owner's box nor make one up in its own call.
- Skip is a reject, with words that tell the model to carry on and say what it assumed.
- The gateway hands an answer to the Task that asked, for the same question. Unlike an approved call it may be taken again: it changes nothing, and a Task that stopped just after it was answered needs it when it resumes.
- A message the Owner sends in a Conversation whose Task waits on a Question is its answer, on every Surface (`qbot.questions.answers`), instead of queueing behind the Task. A chat command is still a command, and a message with files is still a new message.
- At most 3 a Task, within its 5 Proposals. A Schedule's or Watch's run is refused in words: nobody may be there to answer.
- A hijacked agent could use a question to phish. So a question is plain text, and one asked after the Task or its Conversation read external content says so first, and says not to answer with a password, a code or a card number. An answer never approves anything else.
