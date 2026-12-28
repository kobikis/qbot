# qbot

qbot is the Owner's personal assistant. It answers requests, keeps the Owner's notes, lists and to-dos, runs schedules and watches, and acts on the Owner's behalf only with their approval.

## Language

**Owner**:
The one person qbot works for, and the only one who can approve what it proposes.
_Avoid_: User, admin

**qbot**:
The assistant itself: the agent, the product, and the repo.
_Avoid_: Assistant, bot, Claude

**Task**:
One request to qbot and its answer, from the Owner, a Schedule or a Watch.
_Avoid_: Job, errand, Assistant Task

**Conversation**:
Tasks that follow on from each other. Each Task sees the earlier turns. The Owner can delete one for good, with what Memory kept of it; Notes, To-dos and the rest made in it stay.
_Avoid_: Thread, session, chat history

**Note**:
Something the Owner saves for qbot to recall in later Tasks: a title, text and any Attachments. It counts as the Owner's own words. qbot may propose new ones, kept only if the Owner taps Save in the Inbox.
_Avoid_: Memory, document

**List**:
A Note with a name and items in place of text. An item is either plain text the Owner ticks, or a `key: value` entry.
_Avoid_: Checklist, table

**Attachment**:
An image, audio or video file on a Note or on a message to qbot. One on a message reaches only that message's Task.
_Avoid_: Upload, media

**Fact**:
A short fact or standing instruction the Owner writes ("my manager is Dana", "answer in Hebrew"), which qbot gets with every Task, at the end of its instructions and in the Owner's order. At most 50, 300 characters each. Only the Owner adds or changes one; qbot may propose a new Fact or a change to one, which happens only if the Owner taps Remember in the Inbox. An edit shows in the very next Task, in the same Conversation too. It isn't a private read: it is the Owner's own instruction and can end up in web searches and MCP calls, so secrets belong in a Note instead.
_Avoid_: Memory, preference, profile

**To-do**:
Something the Owner has to do, on the Owner's to-do list, sometimes with a due day.
_Avoid_: Task, reminder, action item

**Schedule**:
A Task set to run once or on a repeating rule, in the Owner's time zone: set by the Owner, or proposed by qbot in the very words the Owner would type and kept only if the Owner approves. The morning digest is a Schedule like any other.
_Avoid_: Cron job, routine, reminder

**Tracked value**:
A number a Schedule follows from run to run, such as a fare, each run adding that day's value.
_Avoid_: Metric, KPI, series

**Watch**:
A rule the Owner approved that checks a source (mail, GitHub, calendar) and either tells the Owner or starts a Task when something new appears. qbot may propose one, in the very words the Owner would type.
_Avoid_: Trigger, alert, subscription

**Skill**:
A folder of instructions qbot loads when its description fits the request. Only the Owner adds one.
_Avoid_: Plugin, tool, prompt

**Routine model**:
The Claude model most of qbot's work runs on: every Watch, every Schedule the Owner gave no model of its own, and the Owner's requests that don't need more reasoning. Harder requests run on the **model for harder requests**, with their **Subagents** on the routine model. The Owner can name either for one request, Subagents included.
_Avoid_: Default model, cheap model

**Monthly limit**:
The most qbot spends on Claude in a month, counted from the 1st in the Owner's time zone, on top of each Task's own budget. Once it is reached, no new Task runs on Claude until the next month or until the Owner raises it.
_Avoid_: Quota, cap, spending cap

**Memory**:
What qbot remembers of its past Tasks and recalls in later ones. The Owner can review it and forget it.
_Avoid_: Facts, history, context

**Surface**:
A place where the Owner talks to qbot: its web UI, Slack or Telegram.
_Avoid_: Channel, client, frontend

**Recording**:
Speech the Owner recorded to qbot. Its words are the Owner's own, asked as a question and never run as a command. Audio from anyone else is a file, not a Recording.
_Avoid_: Voice note, clip, audio message

**Plan**:
qbot's own working checklist for one Task: the steps it means to take and which are done. It is not the Owner's to-do list.
_Avoid_: To-do, todo list, checklist

**Subagent**:
A helper qbot hands one part of a Task to, which reports back. It works within the same Task.
_Avoid_: Task, worker, child agent

**Inbox**:
Where everything qbot proposes waits for the Owner's Approve or Reject, and its Questions wait for an answer.
_Avoid_: Queue, approvals list, notifications

**Proposal**:
Something qbot would do or keep that only takes effect once the Owner approves it, such as a Schedule or Watch, a Skill, a Reply, a call to an Ask tool, or a changed list value. One proposed after qbot read external content says so.
_Avoid_: Request, suggestion, pending action

**Question**:
Something qbot asks the Owner in the middle of a Task, which waits for the answer and then carries on with it. The Owner answers in their own words, picks a suggested answer or skips it. It never stands in for an approval. Only the Owner's own Tasks ask one, not a Schedule's or a Watch's.
_Avoid_: Clarification, prompt, form

**Confirmation**:
What a Connection's own server asks the Owner before it makes a call, as Gmail does before it sends mail to someone else. qbot shows the server's words and choices, and only the Owner's tap on one answers it. It comes after qbot's own approval, never instead of it.
_Avoid_: Question, second approval, elicitation

**Private read**:
qbot reading something of the Owner's that isn't public during a Task, such as a Note, a List, recalled Memory, or mail and calendar through an app. Facts are the Owner's instructions, not a private read. A search that finds nothing isn't one. Nor is calling a connection the Owner said answers with public data. After one, tools that could carry what was read to someone else are closed for the rest of the Task.
_Avoid_: Taint, sensitive read

**Operator**:
Whoever runs the server an app's tools talk to, such as Google for both Gmail and Calendar. A private read from one app doesn't close the tools of another app with the same operator.
_Avoid_: Provider, vendor, host

**Connection**:
An app the Owner lets qbot use through its MCP server, added in Settings → Connections with its own sign-in. Where the app offers it, the Owner may sign qbot in read-only: the tools that change things stay Off until they sign in with more. Removing one forgets its sign-in.
_Avoid_: Integration, plugin, hub

**Off / Ask / On**:
What qbot may do with one tool of a Connection: not see it, propose each call in the Inbox, or call it without asking. Every tool starts at Ask, and one the server changed or added waits for the Owner's review before qbot uses it again.
_Avoid_: Disabled / approval / enabled, permission level

**Read / Action**:
A read only looks things up, as the app itself says of the tool; every other tool is an action, which can send, change or delete. The Owner may relabel a tool. An action goes On only past a warning.
_Avoid_: Safe tool, write tool

**Reply**:
A Proposal to answer one email thread: qbot's draft, which the Owner may rewrite before choosing Send or Save as draft. What the Owner changed teaches qbot their voice for later Replies.
_Avoid_: Draft, response, suggested reply

**Browser**:
qbot's own web browser, signed in nowhere, that opens public pages, reads them and fills in search forms for one Task, then forgets everything. It never submits anything on the Owner's behalf; what it finds comes back as links.
_Avoid_: Web agent, computer use, headless browser
