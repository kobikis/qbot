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

**Lists (qbot#10).** The agent adds List items itself (`add_list_items`: 20 a call, 5 calls a Task, and every List limit), each tagged as the agent's with its Task, and never changes a value: a changed value is a Proposal (`change_list_value`, "Change bub from 1234 to 0521112233 in phones?"). It has no tool to tick, remove or delete. An item it added may carry words from mail or a web page, so a Task that reads a List holding one is marked as having read external content (`task_external_reads`); words the Owner edits become theirs.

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
