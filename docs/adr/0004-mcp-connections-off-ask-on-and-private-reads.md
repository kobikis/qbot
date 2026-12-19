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
