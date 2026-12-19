"""The app's timer: each area's timer jobs, run on the app's clock (Schedules now, Watches next)."""

from datetime import timedelta
from typing import Any, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import support.timer_area
from qbot.db import Database
from qbot.settings import Settings
from qbot.timer import Timer, TimerContext, discover_jobs, timer_interval
from support.clients import FakeClock
from support.timer_area.ticker import timer_jobs

pytestmark = pytest.mark.anyio


async def test_each_job_runs_on_its_own_interval_and_a_failing_one_doesnt_stop_the_rest(
    settings: Settings, clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    timer_jobs.runs.clear()
    database = Database(settings.db_path)
    database.migrate()
    timer = Timer(
        discover_jobs(support.timer_area),
        TimerContext(database=database, clock=clock, tasks=cast(Any, None), state=None),
        interval=1,
    )

    await timer.tick()
    clock.advance(timedelta(minutes=10))
    await timer.tick()
    clock.advance(timedelta(minutes=20))
    await timer.tick()

    assert timer_jobs.runs == [
        "tick 09:00",
        "check 09:00",
        "tick 09:10",
        "tick 09:30",
        "check 09:30",
    ]
    assert "Timer job broken failed" in caplog.text


def test_qbots_own_timer_jobs_are_found() -> None:
    assert "schedules" in [job.name for job in discover_jobs()]


def test_the_interval_comes_from_the_env_and_defaults_to_10_seconds() -> None:
    assert timer_interval({}) == 10
    assert timer_interval({"QBOT_TIMER_SECONDS": "0.5"}) == 0.5


def test_the_app_runs_the_timer_while_it_serves(owner: TestClient) -> None:
    app = owner.app
    assert isinstance(app, FastAPI)
    assert app.state.timer.running
