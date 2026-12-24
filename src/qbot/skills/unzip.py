"""A Skill in a zip (or a `.skill`, which is one): its files as a folder upload would send them.

The zip is untrusted. It is read in memory and never extracted to disk; what comes out goes
through the library's own checks (`qbot.skills.library.check_files`), which refuse a path that
leaves the folder and anything that isn't text, and leave scripts out. Here only the zip itself is
checked: its size, how much it unpacks to (counted as it is read, never taken from what the zip
says) and how many files it holds.
"""

import io
import stat
import zipfile
import zlib

from qbot.skills.library import MAX_BYTES, MAX_FILES, SkillFile, SkillRefused

# Room for what the library leaves out (dot-files, files beside the Skill's folder).
MAX_ZIP_BYTES = 2 * MAX_BYTES
MAX_UNPACKED_BYTES = 2 * MAX_BYTES
MAX_ZIP_FILES = 2 * MAX_FILES
# Only these unpack in bounded steps: a small bzip2 or LZMA file can fill the memory in one.
METHODS = frozenset({zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED})
# What Finder adds beside the files it zips.
FINDER_FOLDER = "__MACOSX/"

UNREADABLE = "That file isn't a zip qbot can read. Zip the Skill's folder again and upload that."
TOO_LARGE = "The zip is too large: a Skill may be at most 1 MB."
TOO_MANY = f"The zip has too many files: a Skill may have at most {MAX_FILES}."
LOCKED = "The zip has a password. Upload one without."


def unzip(data: bytes) -> list[SkillFile]:
    """The files in a zip, or `SkillRefused` with one plain reason."""
    if len(data) > MAX_ZIP_BYTES:
        raise SkillRefused(TOO_LARGE)
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return _files(archive)
    except (
        zipfile.BadZipFile,
        zlib.error,
        EOFError,
        NotImplementedError,
        OSError,
        RuntimeError,
        ValueError,
    ):
        raise SkillRefused(UNREADABLE) from None


def _path(entry: zipfile.ZipInfo) -> str:
    """The entry's path. A Mac's zips hold it in UTF-8 without saying so, and `zipfile` then reads
    it as the old DOS characters."""
    if entry.flag_bits & 0x800:
        return entry.filename
    try:
        return entry.filename.encode("cp437").decode("utf-8")
    except UnicodeError:
        return entry.filename


def _files(archive: zipfile.ZipFile) -> list[SkillFile]:
    entries = [
        entry
        for entry in archive.infolist()
        if not entry.is_dir() and not entry.filename.startswith(FINDER_FOLDER)
    ]
    if len(entries) > MAX_ZIP_FILES:
        raise SkillRefused(TOO_MANY)
    files: list[SkillFile] = []
    left = MAX_UNPACKED_BYTES
    for entry in entries:
        if entry.flag_bits & 0x1:
            raise SkillRefused(LOCKED)
        if stat.S_ISLNK(entry.external_attr >> 16):
            raise SkillRefused("The zip has a link in it: a Skill is text files only.")
        if entry.compress_type not in METHODS:
            raise SkillRefused(UNREADABLE)
        with archive.open(entry) as packed:
            content = packed.read(left + 1)
        left -= len(content)
        if left < 0:
            raise SkillRefused(TOO_LARGE)
        # As the browser reads a folder's files, so the same files give the same version.
        files.append(SkillFile(_path(entry), content.decode("utf-8-sig", errors="replace")))
    return files
