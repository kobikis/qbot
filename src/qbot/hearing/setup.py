"""What hearing needs on the Mac, once (`make hearing`): the transcriber's own Python environment
and its three models, under `<data dir>/hearing/`. Each model is named by its exact revision and
checked against its SHA-256 before it is used. Running it again does only what is missing.
"""

import hashlib
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx

from qbot.settings import REPO_ROOT, Settings

WORKER = REPO_ROOT / "scripts" / "hearing" / "worker.py"
REQUIREMENTS = REPO_ROOT / "scripts" / "hearing" / "requirements.txt"
_HUGGING_FACE = "https://huggingface.co"


@dataclass(frozen=True)
class SpeechModel:
    file: str
    what: str
    url: str
    size: int
    sha256: str


_WHISPER_CPP = (
    f"{_HUGGING_FACE}/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1"
)
_IVRIT = (
    f"{_HUGGING_FACE}/ivrit-ai/whisper-large-v3-turbo-ggml/resolve/"
    "2130c78e4a9cb4914cc4df91a1c3031407789705"
)
MODELS = (
    SpeechModel(
        "chooser.bin",
        "Whisper small, which picks the language",
        f"{_WHISPER_CPP}/ggml-small.bin",
        487601967,
        "1be3a9b2063867b937e64e2ec7483364a79917e157fa98c5d94b5c1fffea987b",
    ),
    SpeechModel(
        "hebrew.bin",
        "ivrit.ai's Whisper, for Hebrew",
        f"{_IVRIT}/ggml-model.bin",
        1624555275,
        "c8090411113357097bfafc2b8e228ec1639fa7f5fe4ecb5d054ac0ccef8641b1",
    ),
    SpeechModel(
        "english.bin",
        "Whisper large-v3-turbo, for English",
        f"{_WHISPER_CPP}/ggml-large-v3-turbo.bin",
        1624555275,
        "1fc70f774d38eb169993ac391eea357ef47c88757ef72ee5943879b7e8e2bc69",
    ),
)


def default_home() -> Path:
    return home_in(Settings.from_env().data_dir)


def home_in(data_dir: Path) -> Path:
    return data_dir / "hearing"


def models(home: Path) -> Path:
    return home / "models"


def python(home: Path) -> Path:
    return home / "venv" / "bin" / "python"


def _wanted() -> str:
    """What a finished setup holds, as a hash: a new pin or model asks for `make hearing` again."""
    digest = hashlib.sha256(REQUIREMENTS.read_bytes())
    for model in MODELS:
        digest.update(f"{model.file} {model.sha256}\n".encode())
    return digest.hexdigest()


def is_ready(home: Path) -> bool:
    try:
        return (home / "ready").read_text() == _wanted() and python(home).exists()
    except OSError:
        return False


def download(
    model: SpeechModel,
    folder: Path,
    say: Callable[[str], None] = print,
    transport: httpx.BaseTransport | None = None,
) -> None:
    """The model's file, whole and checked, or nothing: it is renamed into place once its size
    and SHA-256 are right."""
    target = folder / model.file
    if target.is_file() and target.stat().st_size == model.size and _sha256(target) == model.sha256:
        say(f"{model.what}: here already.")
        return
    say(f"{model.what}: downloading {model.size / 1e9:.1f} GB…")
    partial = folder / f".{model.file}.part"
    digest = hashlib.sha256()
    size = 0
    try:
        with (
            httpx.Client(transport=transport, follow_redirects=True, timeout=60) as client,
            client.stream("GET", model.url) as response,
            partial.open("wb") as file,
        ):
            response.raise_for_status()
            for chunk in response.iter_bytes(1024 * 1024):
                size += len(chunk)
                if size > model.size:
                    break
                digest.update(chunk)
                file.write(chunk)
        if size != model.size or digest.hexdigest() != model.sha256:
            raise SystemExit(f"{model.what} didn't match its checksum, so it wasn't kept.")
        partial.replace(target)
    except httpx.HTTPError as error:
        raise SystemExit(f"{model.what} couldn't be downloaded: {error}. Run it again.") from None
    finally:
        partial.unlink(missing_ok=True)


def _sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def set_up(home: Path) -> None:
    uv = shutil.which("uv")
    if uv is None:
        raise SystemExit("uv isn't installed: qbot needs it (see README.md).")
    (home / "ready").unlink(missing_ok=True)
    models(home).mkdir(mode=0o700, parents=True, exist_ok=True)
    venv = home / "venv"
    subprocess.run([uv, "venv", "--quiet", "--clear", "--python", "3.14", str(venv)], check=True)  # noqa: S603
    subprocess.run(  # noqa: S603
        [
            uv,
            "pip",
            "install",
            "--quiet",
            "--require-hashes",
            "--only-binary",
            ":all:",
            "--python",
            str(python(home)),
            "-r",
            str(REQUIREMENTS),
        ],
        check=True,
    )
    for model in MODELS:
        download(model, models(home))
    (home / "ready").write_text(_wanted())
    print("qbot can hear now.")


if __name__ == "__main__":
    if sys.platform != "darwin":
        raise SystemExit("Hearing runs on a Mac's graphics chip.")
    set_up(default_home())
