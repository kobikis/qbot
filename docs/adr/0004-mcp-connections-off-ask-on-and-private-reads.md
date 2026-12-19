# MCP connections: Off, Ask, On; actions stay at Ask; tools close after a private read

qbot reaches other apps only through MCP servers the Owner adds. There is no integration hub of any kind (Pipedream, Zapier, Composio, n8n and so on).

**Off / Ask / On.** Each tool of a connection is set to one of three:
- **Off:** the agent doesn't see it.
- **Ask:** a call is a Proposal that waits in the Inbox, showing exactly what it would do.
- **On:** the agent calls it freely.

Every tool starts at **Ask**. A tool the server later changes or adds isn't used until the Owner reviews it.

**Reads vs actions.**
- A tool is a **read** only if MCP marks it `readOnlyHint`. Anything unmarked, or marked destructive, is an **action**. The Owner may relabel a tool by hand.
- Each connection has **Allow all reads**.
- Actions stay at Ask. Switching one On goes past a warning, because a sent email or a deleted row can't be undone and is how a hijacked agent does harm.

**Private-read closing.** Once a Task has read anything private (a Note, a List, recalled Memory, or mail and calendar through MCP; Facts are the Owner's instructions and are not a private read), the On tools of every connection run by a different operator close for the rest of that Task, in every Subagent too. An operator is a registrable domain, or host:port for localhost. Connections the Owner marks as allowed to receive what qbot read are exempt. A Conversation remembers that one of its Tasks read something private, and its later Tasks start closed, because the earlier turns they see hold what was read.

Why: these rules are what stand between a prompt-injected email and the Owner's data. They are easy to loosen by accident, and surprising without the reasoning.

Origin: software-factory ADR-0017, specs #256/#257 (operators), and the grilling on 2026-12-19 (hubs rejected because one hub domain makes every app one operator, which defeats closing).

## Amendment (qbot#14): where closing is enforced

The agent is assumed hijacked (ADR-0001), so the rule is enforced by the gateway, for every call,
whatever the agent does. The agent's own middleware only keeps the model's view in step.

- **A private read** is a successful call of a gateway tool marked `private_read`. The gateway
  records it for the Task (in the database, so it lasts across the Task's runs and a restart of
  the app), with who already holds what was read: nobody for the Owner's own data, or the
  operator of the connection that answered.
- **An outbound tool** is a gateway tool whose call leaves qbot: an MCP connection's tool, GitHub,
  a web-page fetch. It names its operator; a web page is whoever the call names, so it closes
  after every private read. After a private read, the gateway refuses an outbound tool unless
  every private read so far is held by its own operator, the Owner let it receive what qbot read,
  or it is an Ask tool (the Owner sees every call).
- A refused call reaches the model as words saying the tool exists but is closed, and the Owner
  gets a line under the answer, once per tool: "Skipped Slack (post_message): closed after a
  private read".
- **The model call** is a way out too when it carries Anthropic's own tools (web fetch, web
  search), which run on Anthropic's side and could put what was read in a URL. After a private
  read the gateway refuses a model call that carries any of them.
- A Task whose Conversation read something private starts as having read the Owner's own data.
  A Save as skill drafting Task is handed another Task's answer, so it starts as having read
  what that Task read (held by the same operators).
- **The model's view:** qbot's middleware keeps a private-read flag and the closed tools in the
  agent's state, from the gateway's answers, and leaves the closed tools out of each model call,
  saying they are closed rather than missing. Both fields have reducers, so a read inside a
  Subagent reaches its parent, also from Subagents running side by side. deepagents' default
  general-purpose Subagent is replaced by qbot's own, which carries qbot's middleware in the
  main agent's order: private reads, Skills, then the Facts.
