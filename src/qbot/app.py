"""The qbot app: the FastAPI process that serves the API and the built UI (ADR-0005)."""

from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from httpx import AsyncBaseTransport
from starlette.datastructures import State

from qbot.access_log import log_paths_only
from qbot.auth.ceremonies import Ceremonies
from qbot.auth.guard import local_only
from qbot.browser.driver import BrowserDriver
from qbot.browser.service import Browser, browser_from_env
from qbot.db import Database
from qbot.deps import Clock, utc_now
from qbot.gateway import Gateway, gateway_port
from qbot.gateway.anthropic import AnthropicUpstream
from qbot.gateway.tools import ToolRegistry, discover_tools
from qbot.github.client import GitHubApi
from qbot.github.service import GitHub
from qbot.hearing import setup as hearing_setup
from qbot.hearing.container import Unpacker
from qbot.hearing.hearing import Ears, Hearing
from qbot.hearing.whisper import Whisper
from qbot.mcp.service import McpConnections, McpNetwork
from qbot.mcp.sign_in import MCP_SIGNED_IN_PATH
from qbot.model.ollama import Ollama
from qbot.model.task import TaskModels
from qbot.railways.service import Railways
from qbot.routing import include_area_routers
from qbot.secret_store import SecretStore
from qbot.secret_store.keychain import KeychainSecretStore
from qbot.settings import Settings
from qbot.slack.api import HttpSlackWeb
from qbot.slack.service import SlackService
from qbot.slack.socket_mode import Connect
from qbot.tasks.runner import AgentRunner, StartedRunner, runner_from_env
from qbot.tasks.service import TaskService
from qbot.telegram.api import BotApi, HttpBotApi
from qbot.telegram.service import TelegramService
from qbot.timer import Timer, TimerContext, discover_jobs, timer_interval
from qbot.ui import mount_ui


async def _validation_error(_: Request, error: Exception) -> JSONResponse:
    # FastAPI's default answer repeats what was sent, which may be a pasted secret: leave it out.
    errors: Sequence[Any] = error.errors() if isinstance(error, RequestValidationError) else []
    detail = [{key: e.get(key) for key in ("loc", "msg", "type")} for e in errors]
    return JSONResponse({"detail": detail}, status_code=422)


def create_app(
    settings: Settings | None = None,
    *,
    secret_store: SecretStore | None = None,
    clock: Clock | None = None,
    agent_runner: Callable[[Gateway], AgentRunner] | None = None,
    gateway_tools: ToolRegistry | None = None,
    anthropic: AnthropicUpstream | None = None,
    ollama_transport: AsyncBaseTransport | None = None,
    github_transport: AsyncBaseTransport | None = None,
    timer_seconds: float | None = None,
    mcp_network: McpNetwork | None = None,
    slack_transport: AsyncBaseTransport | None = None,
    slack_connect: Connect | None = None,
    telegram_api: BotApi | None = None,
    browser: BrowserDriver | None = None,
    hearing: Ears | None = None,
    railways_transport: AsyncBaseTransport | None = None,
) -> FastAPI:
    """The app, with its database migrated. Tests pass temp `settings` and fakes; the service
    passes nothing and gets `Settings.from_env()`, the Keychain, the real clock, the agent in
    Docker and every area's gateway tools. Tests pass `anthropic` (an upstream with a fake's
    transport) and `ollama_transport` (to a fake Ollama), which Settings → Model's checks and the
    gateway both use, and `github_transport` (to a fake GitHub), which Settings → GitHub and the
    GitHub tools use (`app.state.github`).

    `agent_runner` builds the runner from the app's gateway: tests and the e2e app pass
    `lambda gateway: InProcessAgentRunner(gateway, <a scripted model>)`. `app.state.gateway.app`
    is the gateway's ASGI app, which `python -m qbot` serves on its own port (`qbot.serve`).

    `mcp_network` is how MCP connections reach their servers (`qbot.mcp`): the real network
    (public HTTPS only) by default; tests pass a fake MCP server's transport.
    `app.state.slack` is qbot's Slack app (`qbot.slack`): tests pass `slack_transport` (a fake
    Slack Web API) and `slack_connect` (a fake Socket Mode WebSocket).

    While the app serves, `app.state.timer` ticks every `timer_seconds` (`QBOT_TIMER_SECONDS`, 10)
    and runs every area's timer jobs (`qbot.timer`).

    `app.state.telegram` is the Telegram bot (`qbot.telegram`), started on the token the Keychain
    holds, if any. Tests pass `telegram_api`, a fake Bot API; otherwise it is Telegram's own.

    `app.state.browser` is the Browser (`qbot.browser`): one fresh browser per Task, through
    `browser`, a driver. Tests pass a fake serving fixture pages; otherwise it is a locked-down
    container per Task, behind the app's filtering proxy (`qbot.browser.container`).

    `app.state.hearing` turns the Owner's recordings into words (`qbot.hearing`), for Slack,
    Telegram and web chat. Tests pass a fake; otherwise a locked-down container opens each one
    and a process on the Mac writes it down.

    `app.state.railways` asks Israel Railways for trains and announcements (`qbot.railways`).
    Tests pass `railways_transport`, to a fake railway.
    """
    settings = settings if settings is not None else Settings.from_env()
    database = Database(settings.db_path)
    database.migrate()
    store = secret_store if secret_store is not None else KeychainSecretStore()
    now = clock if clock is not None else utc_now
    ollama = Ollama(ollama_transport)
    # The app's state, made first so that the gateway's tools reach it (`ToolContext.state`).
    state = State()
    github_api = GitHubApi(github_transport)
    state.github = GitHub(github_api, store, database, now)
    railways = Railways(railways_transport, now)
    state.railways = railways
    gateway = Gateway(
        state=state,
        database=database,
        secret_store=store,
        clock=now,
        tools=gateway_tools if gateway_tools is not None else discover_tools(),
        anthropic=anthropic,
        ollama=ollama,
    )
    mcp = McpConnections(
        database=database,
        secret_store=store,
        clock=now,
        redirect_uri=f"{settings.origin}{MCP_SIGNED_IN_PATH}",
        network=mcp_network,
    )
    # The On and Ask tools of the Owner's MCP connections, as they are at each call.
    gateway.tools.add_source(mcp.gateway_tools)
    runner = (
        agent_runner(gateway)
        if agent_runner is not None
        else runner_from_env(gateway, gateway_port())
    )
    tasks = TaskService(
        database=database,
        clock=now,
        gateway=gateway,
        runner=runner,
        models=TaskModels(
            database, ollama, anthropic=gateway.anthropic, secret_store=store, clock=now
        ),
    )
    # The Browser's tools reach it as `ctx.state.browser`; it discards a Task's browser as the
    # Task ends.
    the_browser = Browser(browser if browser is not None else browser_from_env())
    the_browser.follow(tasks)
    state.browser = the_browser
    ears = (
        hearing
        if hearing is not None
        else Hearing(
            unpack=Unpacker(), transcriber=Whisper(hearing_setup.home_in(settings.data_dir))
        )
    )
    state.hearing = ears
    slack_web = HttpSlackWeb(slack_transport)
    slack = SlackService(
        database=database,
        tasks=tasks,
        clock=now,
        secret_store=store,
        web=slack_web,
        data_dir=settings.data_dir,
        origin=settings.origin,
        hearing=ears,
        mcp=mcp,
        **({"connect": slack_connect} if slack_connect is not None else {}),
    )
    http_telegram: HttpBotApi | None = None
    if telegram_api is None:
        http_telegram = telegram_api = HttpBotApi()
    telegram = TelegramService(
        database=database,
        clock=now,
        tasks=tasks,
        secret_store=store,
        api=telegram_api,
        data_dir=settings.data_dir,
        origin=settings.origin,
        hearing=ears,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
        await tasks.begin()
        await slack.start()
        await telegram.start()
        timer.start()
        if isinstance(runner, StartedRunner):
            runner.start()
        yield
        await timer.stop()
        await slack.aclose()
        await slack_web.aclose()
        await telegram.stop()
        if http_telegram is not None:
            await http_telegram.aclose()
        await tasks.aclose()
        if isinstance(runner, StartedRunner):
            await runner.aclose()
        await the_browser.aclose()
        await ears.aclose()
        await ollama.aclose()
        await mcp.aclose()
        await github_api.aclose()
        await railways.aclose()

    log_paths_only()
    app = FastAPI(title="qbot", openapi_url=None, docs_url=None, redoc_url=None, lifespan=lifespan)
    app.state = state
    app.state.settings = settings
    app.state.database = database
    app.state.secret_store = store
    app.state.clock = now
    app.state.gateway = gateway
    app.state.tasks = tasks
    app.state.ollama = ollama
    app.state.mcp = mcp
    app.state.slack = slack
    app.state.telegram = telegram
    timer = Timer(
        discover_jobs(),
        TimerContext(database=database, clock=now, tasks=tasks, state=app.state),
        interval=timer_seconds if timer_seconds is not None else timer_interval(),
    )
    app.state.timer = timer
    app.state.ceremonies = Ceremonies()
    app.middleware("http")(local_only(settings))
    app.add_exception_handler(RequestValidationError, _validation_error)

    @app.get("/api/health")
    def health() -> dict[str, str]:  # pyright: ignore[reportUnusedFunction]
        return {"status": "ok"}

    include_area_routers(app)
    mount_ui(app, settings.web_dist)
    return app
