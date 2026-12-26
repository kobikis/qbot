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

## Amendment (qbot#16): MCP runs in the app, behind the gateway

The agent is assumed hijacked (ADR-0001), so it never holds a connection's token or an address it
could call. qbot's MCP client runs in the app (`qbot.mcp`), not in the agent: the agent sees each
usable tool as a gateway tool named `<connection>__<tool>` and calls it through the gateway like
any other. There is no MCP client on the agent's side (no LangChain MCP adapter).

- **Where qbot connects.** Streamable HTTP over HTTPS, to the public internet only: never this
  Mac, the local network, the tailnet or Docker. The name is resolved and every address checked
  before connecting, to the address checked; no redirect is followed and no proxy used. The same
  holds for every URL the sign-in metadata names.
- **Sign-in.** OAuth as MCP specifies it (protected-resource metadata, then the authorization
  server's; dynamic client registration where offered, else a pasted client ID and secret; PKCE
  and the resource indicator), or a header token. Tokens live in the Keychain only and are added
  to requests by the app; Remove deletes them. The redirect lands on a UI page, which hands the
  code to the app under the Owner's session.
- **What is offered.** Only a signed-in connection's tools that are Ask or On, reviewed, and whose
  name and schema fit a model tool. The Owner's review pins the definition (name, description,
  schema, hints). Before each call the app lists the tools again; a definition that differs from
  the pinned one is not called, the model is told so, and the card shows it changed until the
  Owner reviews it. A changed action that was On goes back to Ask on review.
- **Ask calls** are Proposals (ADR-0003 amendment) of the kind "MCP call" (mail is shown as mail:
  the amendment on approving in Slack), showing the connection,
  its host, the tool and the arguments exactly as they will be sent. An approval is bound to the
  connection and to the definition the Owner reviewed, so it doesn't carry to a connection added
  again under the same name, or to a tool the server changed since.
- **Untrusted text.** A tool's description (cut to 1,000 characters), its schema and every answer
  are the server's own words: the agent gets them marked as such, the answer capped (a JSON
  answer first loses the blank space between its values, never a value); the Owner sees them as
  plain text. Content that isn't text is named, not passed on.
- **Closing.** Every MCP tool is a private read held by its connection's operator, and marks the
  Task as having read external content; each is an outbound tool of that operator, open after
  another operator's read only if the Owner let the connection receive what qbot read.

## Amendment (qbot#58): a Proposal of qbot's own may call an Ask tool

A Reply (GLOSSARY) is a Proposal kind of qbot's own, not an "MCP call": once the Owner approves it,
the app itself calls the Gmail connection's `reply` (Send) or `create_draft` (Save as draft) with
the body the Owner left in the Inbox (`McpConnections.call_approved`). The Owner's approval is the
Ask, so the call takes the tool at Ask or On, signed in and reviewed, checked against its pinned
definition as every call is; an Off tool, or no Gmail connection, refuses the Reply before it
reaches the Inbox. `read_on`, for model-free reads with no Owner in the loop, stays On only. The
agent never calls those tools through a Reply: its `propose_reply` is a gateway tool with its own
strict input, and what the app sends Gmail is built from that input (`qbot.replies.gmail`).

## Amendment (qbot#72): a search that found nothing is no private read

A private-read call that found nothing of the Owner's (`search_notes` with no matching Note,
`recall` with no matching earlier Task) answers `found_nothing`. The gateway doesn't record it
for the Task and tells the agent it was no private read, so nothing closes. Before this, a Task
that only checked the Notes for something useful, as the model often does first, lost the Browser
and every search for itself and the rest of its Conversation, though it had read nothing.

What a hijacked agent can still learn this way is whether a search of its choosing matches: at
most one bit a call, with the calls capped per Task, and the first search that does match closes
the Task as before. That is far less than the read itself would carry, and it was judged worth
it.

The system prompt and the tools' descriptions also tell the model to read Notes and Memory only
when the request refers to something the Owner saved or asked before, and to do the web research
first when a request needs both. That only changes what the model does: the gateway enforces the
closing whatever it does.

## Amendment (qbot#82): a connection whose answers are public data; a run's tools stay fixed

**Public answers.** Every MCP connection's tools were private reads, because some connections
answer with the Owner's data (mail, calendar, files). A connection that only answers with public
data (prices, news, web search) closed the Browser and every other operator's On tools all the
same. After one market-data call, a Conversation could no longer search the web. Each connection
now has the Owner's switch "Its answers are public data" (`mcp_connections.public_answers`, off by
default). When it's on, its tools aren't `private_read`, so calling them closes nothing. Its
answers are still external content (`qbot.tasks.external_reads`). The switch is the Owner's word,
like "May receive what qbot read": qbot can't tell what a server answers. A server that answers
with something private anyway would get past the rule, so it is for public sources only, never
mail or files, and the card says so.

**A run's tools stay fixed** (`qbot.agent.private_reads`). The model's view changes, the rule
doesn't. PrivateReadMiddleware used to take newly closed tools out of the next model call and
add its note to the system message. Both change the start of the prompt, so the rest of the run
lost the prompt cache. Now:
- a run leaves out, and names in its system message, only the tools closed **as it started**:
  the gateway's list at the start, or what a Subagent's parent had closed when it handed over;
- a tool that closes **during** the run stays in its list, and the note goes into the result of
  the call that closed it (for a Subagent, into its report too). The note stays in the thread;
- a call to it reaches the gateway, which refuses it in words as before.

So the model is told once, where it reads it next, and the gateway stays the control, as it
always was. The next run, a later Task of the Conversation or this Task after an approval,
starts with the tool left out. `tool_search` never finds a closed tool (ADR-0003 amendment
qbot#80).

## Amendment (qbot#110): Israel Railways, asked by qbot itself

"qbot reaches other apps only through MCP servers the Owner adds" has a second exception, after
GitHub (ADR-0001 amendment qbot#17). The railway's MCP server runs only on the machine that calls
it, and qbot reaches MCP servers only on the public internet, so qbot asks the railway itself
(`qbot.railways`).

- **Three fixed addresses**, all at `rail-api.rail.co.il`: stations, trains and announcements. The
  app sends the requests and follows no redirect; the agent never names an address.
- **No account and no secret.** The key it sends is the one rail.co.il gives every visitor's browser.
- **Outbound, not a private read.** A timetable is public data, so reading it closes nothing. A
  question carries a station pair, a day and a time to the railway, so the tools close after a
  private read, like any other operator's. A train that fits the Owner's calendar therefore can't
  be looked up in the same Task: letting the railway receive what qbot read is the Owner's
  decision, not made here.
- **External content.** Every answer marks its Task before it goes back.

This isn't a pattern for reaching apps that hold the Owner's data: those stay MCP connections.

## Amendment (qbot#121): a server may ask the Owner to confirm a call

Some servers ask a person before they act: Gmail does before it sends mail to anyone else. MCP
does this with a form (elicitation, revision 2026-07-28), and qbot used to offer no such thing, so
those calls failed. qbot now shows the Owner the server's question and passes on their answer. The
rest of qbot's own rules stay: an Ask call is still approved in qbot first.

- **When.** Only after a server refused a Task's call because the client can't ask (error -32021,
  the call not made) does qbot make that call again saying that it can. Every other call, and
  every other server, keeps the older protocol. A call with no Task behind it (a Watch's check)
  never asks. No other client capability is offered: no roots, no sampling, no links to open.
- **The model neither words nor answers it.** It gets an id, and may only call `confirm_action`
  with it, which pauses the run (`interrupt_on`). The question, the choices and the call the Owner
  sees are what the app kept, not what the agent sent. The server's words don't go to the model.
- **Only the Owner's tap answers it**, on one of the server's own choices. A message in the chat
  isn't an answer, unlike a Question's (ADR-0003 amendment qbot#116), and qbot never answers by
  itself, even though the Owner just approved the call: the server asked for a person. Reject
  sends the server nothing. "Always allow", where a server offers it, is the Owner's to pick; it
  changes what that server asks, not what qbot asks.
- **The same call, once.** The choice goes with exactly the call the server asked about, to the
  same connection, and only while the tool is still listed as the Owner reviewed it. It is marked
  as sent before it goes, so a Task that resumes never sends it twice: it says that the outcome
  isn't known.
- **Read strictly.** One form with one choice field, of at most 8 choices, and a message of at most
  3,000 characters, shown as plain text and never cut. Anything else is refused in words. At most
  10 a Task; they don't count towards its 5 Proposals.
- **A Reply** (amendment qbot#58) comes to the same question on Send. The model hears only whether
  it was sent; Gmail's words go to the Owner.

## Amendment: approving in Slack with fewer words

Most of what the Owner was asked in Slack was to approve a lookup, shown as JSON, that they then
approved within seconds. Being asked that often teaches a person to tap without reading, which is
worth less than being asked rarely and clearly.

- **"Always allow"** beside Approve on an Ask call, in Slack, puts that tool On, as its switch in
  Settings → Connections would. Only for a tool the app lists as a read, never an action or mail:
  those still go On only in Settings, with its confirmation. It is refused, and the Proposal goes
  on waiting, unless the connection is the same, the server's definition is still the one the
  Owner reviewed, and it is still a read. Slack asks once more before it takes the tap. The switch
  is the Owner's alone: the agent can't ask for it or see the button. The switch and the approval
  are one write: both happen, or neither.
- **Tasks under way**, that one or another, still pause before a tool that has just gone On, and
  a run can be paused on several calls to it.
  Each keeps the Owner's own decision: one they rejected doesn't run. A later call
  goes through as an On tool's does, so it closes after a private read; the call the Owner saw and
  approved still runs, as every approved Ask call does.
- **Mail is shown as mail**: To, Cc, Bcc, Subject, what it answers, the connection, and the body
  last, with Send (or Save draft) and Reject. Only Gmail's own server's `send_message`, `reply`
  and `create_draft`, and only when every argument is one of those: an attachment, an HTML body,
  an argument qbot doesn't know, a line break in an address or an invisible character anywhere,
  and the exact JSON shows instead, which writes such a character out as `\uXXXX`. So nothing that
  would be sent is ever left out of what is approved.
- **A Reply** (amendment qbot#58) has no JSON to fall back on: one with an invisible character in
  its To, subject or body is refused, and the agent told to write it again. The Owner's own edit is
  sent as they left it.

## Amendment (qbot#98): a sign-in asks for no more than the Owner chose

Off, Ask and On limit what qbot does, but Connect asked for every scope in the server's
`scopes_supported`, so the refresh token could do far more: Gmail's could delete all mail. The
Owner now chooses before going to the consent page, with the exact scopes shown: **read-only** or
**full access** (`qbot.mcp.scopes`). A new connection starts out at read-only.

- **Which scopes only read.** Neither OAuth nor MCP says, and servers name them their own way. A
  scope is read-only only when its name says so plainly (`read` or `readonly` first or last, and
  nothing that changes things) or it is in a short list checked against its vendor's docs. Everything else
  counts as more: guessing wrong that way costs a sign-in, the other way hands over more than the
  Owner chose. Where nothing reads only, or there is nothing more than reading, there is no choice
  and Connect asks for everything as before (Notion offers one scope, `default`).
- **A read-only sign-in turns off what needs more.** A tool that both the server and the Owner call
  an action is Off, whatever its switch said; the Owner's switch is back once they sign in with full
  access. Turning one on asks for that sign-in. A tool the Owner relabelled a read stays usable,
  since many servers mark none, and the server has the last word: when it says a call needs a
  scope the sign-in lacks, the card asks for a new sign-in.
- **What was granted is shown**, as the server said it, not as qbot asked. The two can differ: the
  Owner may untick some at the consent page (a full sign-in cut down to reads counts as
  read-only), and Slack adds each sign-in's scopes to the earlier
  ones. If a server grants more than a read-only choice, the card says so, and those tools stay Off.
- **Dynamic registration** still names every scope, as the most this client may ever ask for;
  the token holds only what the Owner's sign-in asked.
- **Earlier sign-ins** keep working as they did. The card says their access isn't known until the
  Owner signs in again.
