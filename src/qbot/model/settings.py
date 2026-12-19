"""The model settings as stored: one row in `model_settings`, the defaults until the Owner saves.

Each Task reads them when it starts, so a change takes effect on the next Task.
"""

import sqlite3
from dataclasses import dataclass, replace
from typing import Literal

from qbot.model.catalog import (
    BUDGET_DEFAULT_USD,
    DEFAULT_HARDER_MODEL,
    DEFAULT_OLLAMA_URL,
    DEFAULT_ROUTINE_MODEL,
)
from qbot.model.monthly import LIMIT_DEFAULT_USD

Provider = Literal["anthropic", "ollama"]


@dataclass(frozen=True)
class KeyCheck:
    works: bool
    at: str


@dataclass(frozen=True)
class ModelSettings:
    provider: Provider = "anthropic"
    routine_model: str = DEFAULT_ROUTINE_MODEL
    harder_model: str = DEFAULT_HARDER_MODEL
    task_budget_cents: int = round(BUDGET_DEFAULT_USD * 100)
    monthly_limit_cents: int = round(LIMIT_DEFAULT_USD * 100)
    ollama_url: str = DEFAULT_OLLAMA_URL
    ollama_model: str | None = None
    key_check: KeyCheck | None = None

    @property
    def task_budget_usd(self) -> float:
        return self.task_budget_cents / 100

    @property
    def monthly_limit_usd(self) -> float:
        return self.monthly_limit_cents / 100


def load(db: sqlite3.Connection) -> ModelSettings:
    row = db.execute("SELECT * FROM model_settings WHERE id = 1").fetchone()
    if row is None:
        return ModelSettings()
    check = (
        None
        if row["key_checked_at"] is None
        else KeyCheck(works=bool(row["key_works"]), at=row["key_checked_at"])
    )
    return ModelSettings(
        provider=row["provider"],
        routine_model=row["routine_model"],
        harder_model=row["harder_model"],
        task_budget_cents=row["task_budget_cents"],
        monthly_limit_cents=row["monthly_limit_cents"],
        ollama_url=row["ollama_url"],
        ollama_model=row["ollama_model"],
        key_check=check,
    )


def save(db: sqlite3.Connection, settings: ModelSettings) -> None:
    check = settings.key_check
    db.execute(
        "INSERT INTO model_settings (id, provider, routine_model, harder_model, "
        "task_budget_cents, monthly_limit_cents, ollama_url, ollama_model, key_checked_at, "
        "key_works) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (id) DO UPDATE SET provider = excluded.provider, "
        "routine_model = excluded.routine_model, harder_model = excluded.harder_model, "
        "task_budget_cents = excluded.task_budget_cents, "
        "monthly_limit_cents = excluded.monthly_limit_cents, "
        "ollama_url = excluded.ollama_url, ollama_model = excluded.ollama_model, "
        "key_checked_at = excluded.key_checked_at, key_works = excluded.key_works",
        (
            settings.provider,
            settings.routine_model,
            settings.harder_model,
            settings.task_budget_cents,
            settings.monthly_limit_cents,
            settings.ollama_url,
            settings.ollama_model,
            None if check is None else check.at,
            None if check is None else int(check.works),
        ),
    )


def with_key_check(db: sqlite3.Connection, check: KeyCheck | None) -> ModelSettings:
    updated = replace(load(db), key_check=check)
    save(db, updated)
    return updated
