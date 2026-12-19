"""A drafting Task (Save as skill) is told how to draft its Skill, with the request and the answer
it learns from as data. Any other Task is told nothing of it."""

import sqlite3

from qbot.skills.proposals import drafting_prompt


def prompt_part(db: sqlite3.Connection, task_id: str) -> str | None:
    return drafting_prompt(db, task_id)
