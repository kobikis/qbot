# Owner data lives with the app; the agent reads and proposes through the gateway

All Owner data is in the app's SQLite database under `~/.local/share/qbot/`, with Attachments as files beside it. That covers:
- Notes and Lists;
- Facts and Memory;
- To-dos;
- Schedules and Watches;
- the Inbox;
- Conversations, as the deepagents checkpointer's state.

The agent reaches this data only through typed gateway calls:
- **Reads:** search Notes and Lists, read Facts, recall past Tasks, list To-dos.
- **Writes:** Proposals, which take effect only when the Owner approves them, plus the automatic adds the Owner allowed: To-dos and List items, tagged as the agent's and capped, and, in a run of a Schedule only, that Schedule's tracked values (`track_value`: a checked name and unit and a number, at most 10 a run, 20 series a Schedule, one point a day). qbot writes the line under the answer itself.

**Why:** a hijacked agent must not be able to edit Facts, Schedules or Skills, or silently change a stored phone number. In software-factory the Assistant's notes and memory lived in its zone, a folder mounted into the container. Here the container mounts nothing, so its worst case is a wrong answer or a rejected Proposal. Keeping the checkpointer's state in the app also means a dead or rebuilt container never loses a Conversation or a pending approval.

**Lists (qbot#10).** The agent adds List items itself (`add_list_items`: 20 a call, 5 calls a Task, and every List limit), each tagged as the agent's with its Task, and never changes a value: a changed value is a Proposal (`change_list_value`, "Change bub from 1234 to 0521112233 in phones?"). It has no tool to remove or delete. An item it added may carry words from mail or a web page, so a Task that reads a List holding one is marked as having read external content (`task_external_reads`); words the Owner edits become theirs.

**Ticking List items (2026-12-26).** The Owner asked to say "I bought milk" and have it ticked, so the agent also ticks and unticks plain items itself (`tick_list_items`: 20 a call, 5 calls a Task), only on a List and items that exist. It asks no approval because nothing is lost: the item stays on the List, one tap unticks it, and qbot writes "Ticked milk on groceries." under the answer. The worst a hijacked agent can do with it is a wrong tick the Owner sees. Removing, clearing and deleting stay the Owner's.

## Consequences
- Every agent step makes one local call to save its state, which costs a few milliseconds.
- Everything that needs no model works while the agent is down:
  - the UI;
  - `note`, `todo` and `list` commands;
  - approvals;
  - Watch checks and tell-me notices.
- Tasks queue until the agent is back, and a Task in flight resumes once.
  - A resumed Task re-runs the step that was under way from its start, so every gateway tool must be safe to run twice.
  - If it stops a second time, it fails and the Owner asks again.
- Attachments on a chat message reach only that message's Task (qbot#9). The app checks them and hands them to the agent with the Task, and keeps nothing on disk. The agent adds an image's bytes to that Task's model calls only, never to the Conversation's saved state, so later Tasks know the file's name but not its contents.

## Amendment (qbot#19): Watches are checked by the app

A watch's check runs in the app on its timer (`qbot.watches.timer_jobs`), every 30 minutes, with no model: through the MCP connections the app holds the sign-ins for (`McpConnections.read_on`: Gmail's `search_threads`, Calendar's `list_events`, only when the Owner has that tool On) and GitHub's notifications token. So checks and "tell me" notices keep working while the agent is down; a Task an "ask" watch starts queues until the agent is back. What a check reads is someone else's text: a title or sender is cut to 200 characters, kept on one line and shown as plain text (a notice's Task is marked plain and as having read external content). An "ask" watch's Task gets only the Owner's instruction and the item's id (characters ids are made of), never its subject or sender.

## Amendment (qbot#52): qbot proposes Schedules and Watches in the Owner's words

The agent may propose a Schedule (`propose_schedule`, qbot#56) or a Watch (`propose_watch`,
qbot#59), as it proposes a Fact: a Proposal kind (ADR-0003 amendment), never a write. Its `words`
are exactly what the Owner would type after `schedule` or `watch` in chat, read by the same
parsers (`parse_schedule_words`, `parse_watch_words`), so qbot can never propose a rule the Owner
couldn't type; words they can't read are refused in the parser's words before the Owner sees
anything. The Inbox shows the words and what they were read as. Approve makes it just as the
Owner's own is made once approved, answering where the proposing Task answers
(`qbot.surfaces.places.task_thread`). Words like "tomorrow" mean what they meant when it was
proposed.

A proposal from a Task that read external content (`task_external_reads`), or whose Conversation
did (its thread holds those words), is shown, not refused: its detail starts with "Proposed after
reading external content" on every Surface. The words are shown on one line, as they were read.

No repeats (qbot#62, `qbot.inbox.repeats`), since the morning digest sees the same flight every
day: one identical to a Proposal already waiting isn't opened again (the agent is told it waits);
one the Owner rejected is refused for 30 days (their own Reject only, `proposals.decided_by`, not
a run a Schedule's next run replaced); a Task opens at most 3, Schedules and Watches together; and
one that exists already, approved or the Owner's own, isn't proposed while it exists.
"Identical" is what the words were read as (`schedule_key`, `watch_key`), not their spelling.

## Amendment (qbot#70): qbot proposes Notes

The agent may propose new Notes (`propose_notes`), as it proposes a Fact: a Proposal kind, never a
write. A Note counts as the Owner's own words, so none exists until the Owner taps Save, and one
kept that way is then a Note like any other.
- **One Proposal holds several Notes** (up to 10), saved or rejected together: a message with many
  things in it costs one tap, and a Task may open only 5 Proposals.
- **Shown whole.** Their titles and texts are at most 20,000 characters together, what the Inbox
  shows uncut; more is refused before the Owner sees it. Telegram and Slack give no Save button for
  one too long to read there, as for any Proposal.
- **New Notes only.** It can't change or add to a Note, so it can't alter the Owner's words, and
  files on the message don't go with a proposed Note.
- It says "Proposed after reading external content" first when the Task or its Conversation did.

## Amendment: the Owner can delete a Conversation

"Forget" in Settings → Memory took a Task's summary and left the Conversation itself, in the Chat
page, the agent's saved thread and the Proposals. The Chat page's "Past conversations" now deletes
one for good (`qbot.conversations.delete`).

- **What goes:** its Tasks, the agent's checkpoints, its Proposals and Skill offers, where it
  answered on Slack and Telegram, and what Memory kept of it. A reply in its Slack thread, or to
  its Telegram message, starts a new Conversation. The messages already sent there stay there.
- **What stays:** what the Owner got out of it (Notes, Lists, To-dos, Facts, Skills, Schedules,
  Watches, tracked values, Reply examples), each with a Delete or Forget of its own, and its cost
  alone (`deleted_task_costs`), or deleting would raise the monthly limit.
- **Not while it works** or waits in the Inbox: the Owner is told to wait or decide first.
- **Gone from the file too.** SQLite otherwise leaves deleted words in the file until it reuses the
  space, so every connection sets `secure_delete`, and Memory's search index does the same.
- **A Proposal the Owner rejected in it is forgotten too,** so qbot may propose the same again
  within the 30 days (qbot#62).
- Copies of the database made earlier, and what the model's provider keeps, are out of its reach.
