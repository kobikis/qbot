"""Which agent code an image holds: `make agent-image` labels the image with `agent_code_hash()`
(`python -m qbot.container.code_hash` prints it), and the app compares that label with the hash
of its own copy before each Task, refusing a stale image. One function for both, so they agree.
"""

import hashlib
from pathlib import Path

from qbot.settings import REPO_ROOT

CODE_LABEL = "qbot.agent-code"

# What docker/agent.Dockerfile copies in: these files, and every file under these folders.
IMAGE_FILES = (
    ".python-version",
    "pyproject.toml",
    "uv.lock",
    "docker/agent.Dockerfile",
    "src/qbot/__init__.py",
)
IMAGE_FOLDERS = ("src/qbot/agent",)


def image_files(
    root: Path = REPO_ROOT,
    files: tuple[str, ...] = IMAGE_FILES,
    folders: tuple[str, ...] = IMAGE_FOLDERS,
) -> list[str]:
    """The image's files, relative to the repo with `/`, sorted. Bytecode caches are left out.
    The agent's by default; the Browser's image names its own (`qbot.browser.container`)."""
    found: set[str] = set(files)
    for folder in folders:
        for path in (root / folder).rglob("*"):
            if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
                found.add(path.relative_to(root).as_posix())
    return sorted(found)


def files_hash(names: list[str], root: Path = REPO_ROOT) -> str:
    """A SHA-256 over each file's path and contents: the same files, the same hash."""
    digest = hashlib.sha256()
    for name in names:
        contents = hashlib.sha256((root / name).read_bytes()).hexdigest()
        digest.update(f"{name}\0{contents}\n".encode())
    return digest.hexdigest()


def agent_code_hash(root: Path = REPO_ROOT) -> str:
    """A SHA-256 over each agent image file's path and contents."""
    return files_hash(image_files(root), root)


if __name__ == "__main__":
    print(agent_code_hash())
