"""What every Task is told about the Owner's to-do list (ported from software-factory #263, #270):
a dated to-do is how the Owner is reminded, so qbot never says it can't remind them."""

import sqlite3

PROMPT = (
    "The Owner has a to-do list. When your answer has action items for the Owner, add each with "
    "add_todo, with its due day when you know it, and write the rest of your answer so it reads "
    "well without repeating them. A to-do is the Owner's, not your Plan (write_todos): only what "
    "they must do themselves, never research you can do with your tools, and not again what an "
    "earlier answer in this conversation already added. Before you add any from mail, the "
    "calendar or a digest, call read_todos once: add only what isn't there already, even in "
    "other words, or done lately. Reading the list closes your tools that go out of qbot, mail, "
    "the calendar and the web included, for the rest of the Task. So finish with those first, "
    "every page you need, and never call read_todos in the same turn as one of them. A to-do the "
    "Owner asks you for outright needs no such look.\n"
    "A dated to-do is how the Owner is reminded on a day: it stays on their To-dos page with its "
    "date, marked due on the day, until they mark it done. So never tell the Owner you can't "
    "remind them: add the to-do with its due day and tell them the to-do and its date."
)


def prompt_part(db: sqlite3.Connection, task_id: str) -> str | None:
    return PROMPT
