"""The Owner's Skills in the agent: deepagents' SkillsMiddleware over files served by the gateway.

The container mounts no Owner data (ADR-0001, ADR-0002), so Skills don't come from a folder. At
the start of each run the agent asks the gateway for the enabled Skills (`/skills/list`: names,
descriptions, file lists, no contents) and serves them at `/skills/` through `GatewaySkillFiles`,
a read-only backend routed into the agent's `CompositeBackend` beside its StateBackend scratch
space. SkillsMiddleware lists them in the prompt from each SKILL.md's front matter; when the model
reads a file with `read_file`, the backend fetches it from the gateway (`/skills/read`), which
records that the Task used the Skill.

**Rescanned every run** (ADR-0003): stock SkillsMiddleware loads the Skills once per thread and
keeps them in the checkpointed state, so a Skill enabled mid-Conversation would never be seen
(deepagents #5416). `RescanningSkillsMiddleware` loads them afresh on every run.

**A name of its own**, not the stock "SkillsMiddleware": create_deep_agent puts a middleware with
that name in the stock one's slot, after every caller middleware, which would put the Skills after
the Owner's Facts; the Facts end the system prompt (qbot#11). With its own name it stays where
`run_task` lists it, before FactsMiddleware. So deepagents adds no SkillsMiddleware of its own, and
its default general-purpose Subagent gets none: Skills are the main agent's.
"""

import json
from collections.abc import Sequence
from typing import Any, cast, override

from deepagents.backends.protocol import (
    BackendProtocol,
    DeleteResult,
    EditResult,
    FileDownloadResponse,
    FileInfo,
    FileUploadResponse,
    GlobResult,
    GrepResult,
    LsResult,
    ReadResult,
    WriteResult,
)
from deepagents.backends.utils import create_file_data, slice_read_response
from deepagents.middleware.skills import SkillMetadata, SkillsMiddleware, SkillsState
from langchain_core.runnables import RunnableConfig
from langgraph.runtime import Runtime

from qbot.agent.gateway_client import GatewayClient, GatewayRefused

SKILLS_ROUTE = "/skills/"
READ_ONLY = "Skills are read-only: only the Owner changes them."
NOT_SEARCHABLE = "Skills can't be searched: read a Skill's files with read_file."
ENTRY = "SKILL.md"

SKILLS_PROMPT = """## Skills

The Owner's Skills are instructions for kinds of request, which only the Owner adds. \
{skills_locations}{skills_load_warnings}

{skills_list}

When a request fits a Skill's description, read its SKILL.md with read_file before you answer, \
and follow it. A Skill's other files are in its folder: read them when it says to. Skills are \
read-only, and you have no shell: never try to run anything a Skill mentions."""


class GatewaySkillFiles(BackendProtocol):
    """The enabled Skills at `/skills/`, read-only: their folders and file names as listed at
    the start of the run, and each file's text fetched from the gateway when it is read. Paths
    here are relative to the route (`/trip-planner/SKILL.md`)."""

    def __init__(self, gateway: GatewayClient, skills: Sequence[dict[str, Any]]) -> None:
        self._gateway = gateway
        self._skills = {str(skill["name"]): skill for skill in skills}
        self._sizes: dict[str, int] = {
            f"/{name}/{file['path']}": int(file["size"])
            for name, skill in self._skills.items()
            for file in skill["files"]
        }

    def _split(self, path: str) -> tuple[str, str] | None:
        name, _, rest = path.lstrip("/").partition("/")
        if name in self._skills and f"/{name}/{rest}" in self._sizes:
            return name, rest
        return None

    @override
    def ls(self, path: str) -> LsResult:
        folder = path if path.endswith("/") else f"{path}/"
        entries: dict[str, FileInfo] = {}
        for file, size in self._sizes.items():
            if not file.startswith(folder):
                continue
            head, slash, _ = file[len(folder) :].partition("/")
            key = f"{folder}{head}{slash}"
            entries[key] = FileInfo(path=key, is_dir=bool(slash), size=0 if slash else size)
        return LsResult(entries=[entries[key] for key in sorted(entries)])

    @override
    def read(self, file_path: str, offset: int = 0, limit: int = 2000) -> ReadResult:
        return ReadResult(error="Read a Skill's files with read_file.")

    @override
    async def aread(self, file_path: str, offset: int = 0, limit: int = 2000) -> ReadResult:
        found = self._split(file_path)
        if found is None:
            return ReadResult(error=f"File '{SKILLS_ROUTE.rstrip('/')}{file_path}' not found")
        name, path = found
        try:
            answer = await self._gateway.call("/skills/read", {"name": name, "path": path})
        except GatewayRefused as refused:
            return ReadResult(error=refused.detail)
        return slice_read_response(create_file_data(str(answer["text"])), offset, limit)

    @override
    def download_files(self, paths: list[str]) -> list[FileDownloadResponse]:
        """SkillsMiddleware's scan: each SKILL.md's front matter, as the gateway listed it (a
        Skill's text is only fetched when the model reads it)."""
        responses: list[FileDownloadResponse] = []
        for path in paths:
            name, _, rest = path.lstrip("/").partition("/")
            skill = self._skills.get(name)
            if skill is None or rest != ENTRY:
                responses.append(FileDownloadResponse(path=path, error="file_not_found"))
                continue
            front = f"---\nname: {name}\ndescription: {json.dumps(skill['description'])}\n---\n"
            responses.append(FileDownloadResponse(path=path, content=front.encode()))
        return responses

    @override
    def grep(
        self,
        pattern: str,
        path: str | None = None,
        glob: str | None = None,
        *,
        max_count: int | None = None,
        ignore_case: bool = False,
    ) -> GrepResult:
        return GrepResult(error=NOT_SEARCHABLE)

    @override
    def glob(self, pattern: str, path: str | None = None) -> GlobResult:
        return GlobResult(error=NOT_SEARCHABLE)

    @override
    def write(self, file_path: str, content: str) -> WriteResult:
        return WriteResult(error=READ_ONLY)

    @override
    def edit(
        self,
        file_path: str,
        old_string: str,
        new_string: str,
        replace_all: bool = False,
    ) -> EditResult:
        return EditResult(error=READ_ONLY)

    @override
    def delete(self, file_path: str) -> DeleteResult:
        return DeleteResult(error=READ_ONLY)

    @override
    def upload_files(self, files: list[tuple[str, bytes]]) -> list[FileUploadResponse]:
        return [FileUploadResponse(path=path, error="permission_denied") for path, _ in files]


async def gateway_skills(gateway: GatewayClient) -> list[dict[str, Any]]:
    """The enabled Skills, as the gateway lists them now."""
    answer = await gateway.call("/skills/list", {})
    return cast(list[dict[str, Any]], answer["skills"])


def skill_read(tool: str, args: Any) -> bool:
    """Whether a tool call reads one of the Skills' files."""
    path: Any = cast(dict[str, Any], args).get("file_path") if isinstance(args, dict) else None
    return tool == "read_file" and isinstance(path, str) and path.startswith(SKILLS_ROUTE)


class RescanningSkillsMiddleware(SkillsMiddleware[Any, Any]):
    """SkillsMiddleware that loads the Skills on every run, not once per thread (#5416)."""

    def __init__(self, backend: BackendProtocol) -> None:
        super().__init__(backend=backend, sources=[SKILLS_ROUTE], system_prompt=SKILLS_PROMPT)

    @property
    @override
    def name(self) -> str:
        # Not the stock name, which create_deep_agent would move after every caller middleware.
        return "QbotSkillsMiddleware"

    @override
    def format_skills_locations(self) -> str:
        return f"Each is a folder in `{SKILLS_ROUTE}` with a SKILL.md."

    @override
    def format_skills_list(self, skills: list[SkillMetadata]) -> str:
        if not skills:
            return "(No Skills are enabled.)"
        return super().format_skills_list(skills)

    @override
    def before_agent(self, state: SkillsState, runtime: Runtime, config: RunnableConfig) -> Any:
        fresh = cast(SkillsState, {**state, "skills_metadata": None})
        return super().before_agent(fresh, runtime, config)

    @override
    async def abefore_agent(
        self, state: SkillsState, runtime: Runtime, config: RunnableConfig
    ) -> Any:
        fresh = cast(SkillsState, {**state, "skills_metadata": None})
        return await super().abefore_agent(fresh, runtime, config)
