"""Archive/SFX extraction for dropped Mods.

The community-distributed Mod ``.exe`` packages are self-extracting archives
(7-Zip / WinRAR / Bandizip SFX), not installers we should run.  They are read
as archives by a bundled 7-Zip with a single built-in password (see
``ARCHIVE_PASSWORD``), with stdin closed so 7-Zip can never block on an
interactive password prompt.

The pipeline mirrors JASM's proven implementation:

* detect real self-extracting archives by reading the PE overlay signature
  (7-Zip also happily "opens" ordinary PE files and extracts their sections);
* run 7-Zip non-interactively (``-p<password>``, ``-sccUTF-8``, stdin closed);
* classify failures into distinct reasons so the UI can explain them;
* never execute the dropped file and never log/return the password.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from enum import Enum
from pathlib import Path, PurePosixPath

from . import startup_log

# 国内社区 Mod 包统一使用的内置解压密码（与 JASM 的 ModArchivePassword 一致）。
# 按用户要求不弹框、不做密码簿；此常量不得出现在日志、异常或通知里。
ARCHIVE_PASSWORD = "x77syq"

_ARCHIVE_SUFFIXES = {".zip", ".rar", ".7z"}
_EXE_SUFFIXES = {".exe"}
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_MINIMUM_FREE_BYTES = 64 * 1024 * 1024
_SEVEN_ZIP_TIMEOUT = 600

_MZ = b"MZ"
_PE_SIGNATURE = b"PE\0\0"
_SECTION_HEADER_SIZE = 40
_MAX_SECTIONS = 96
_SECTIONS_SEARCH_BYTES = 1024 * 1024
_SIGNATURES = (
    ("rar5", bytes((0x52, 0x61, 0x72, 0x21, 0x1A, 0x07, 0x01, 0x00))),
    ("rar4", bytes((0x52, 0x61, 0x72, 0x21, 0x1A, 0x07, 0x00))),
    ("7z", bytes((0x37, 0x7A, 0xBC, 0xAF, 0x27, 0x1C))),
    ("zip", b"PK\x03\x04"),
)


class ArchiveFailureReason(str, Enum):
    NOT_AN_ARCHIVE = "not_an_archive"
    WRONG_PASSWORD = "wrong_password"
    CORRUPT = "corrupt"
    DISK_FULL = "disk_full"
    EMPTY_OUTPUT = "empty_output"
    TOOL_FAILED = "tool_failed"


class ArchiveExtractionError(Exception):
    """Typed extraction failure; ``str(exc)`` is safe to show to the user."""

    def __init__(
        self,
        reason: ArchiveFailureReason,
        message: str,
        *,
        archive: Path | None = None,
    ) -> None:
        super().__init__(message)
        self.reason = reason
        self.archive = archive


def redact_command(args: list[str] | tuple[str, ...]) -> str:
    """Render a command line safe for logs (any ``-p...`` becomes ``-p***``)."""
    rendered = []
    for arg in args:
        text = str(arg)
        if text.startswith("-p"):
            text = "-p***"
        else:
            text = shlex.quote(text)
        rendered.append(text)
    return " ".join(rendered)


def _bundle_dirs() -> list[Path]:
    dirs: list[Path] = []
    # 1) Nuitka / frozen executable next to its payload.
    try:
        exe_dir = Path(sys.executable).resolve().parent
    except OSError:
        exe_dir = None
    if exe_dir is not None:
        dirs.extend(
            [
                exe_dir / "payload" / "7z",
                exe_dir / "assets" / "7z",
            ]
        )
    # 2) Development checkout / portable root (run.py lives at repo root).
    try:
        argv_dir = Path(sys.argv[0]).resolve().parent
    except OSError:
        argv_dir = None
    if argv_dir is not None:
        dirs.extend(
            [
                argv_dir / "payload" / "7z",
                argv_dir / "assets" / "7z",
            ]
        )
    try:
        repo_root = Path(__file__).resolve().parents[3]
    except IndexError:
        repo_root = None
    if repo_root is not None:
        dirs.append(repo_root / "assets" / "7z")
    # Deduplicate while preserving order.
    seen: set[str] = set()
    unique: list[Path] = []
    for directory in dirs:
        key = str(directory).lower()
        if key in seen:
            continue
        seen.add(key)
        unique.append(directory)
    return unique


def find_7z() -> Path | None:
    """Locate the bundled 7-Zip first, then fall back to a system install."""
    override = os.environ.get("WUWA_7Z_PATH", "")
    if override:
        candidate = Path(override)
        if candidate.is_file():
            return candidate
    for directory in _bundle_dirs():
        candidate = directory / "7z.exe"
        if candidate.is_file():
            return candidate
    for name in ("7z", "7za"):
        found = shutil.which(name)
        if found:
            candidate = Path(found)
            if candidate.is_file():
                return candidate
    roots: list[Path] = []
    for env in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        value = os.environ.get(env)
        if value:
            roots.append(Path(value))
    local = os.environ.get("LOCALAPPDATA")
    if local:
        roots.append(Path(local) / "Programs")
    roots.extend([Path(r"C:\Program Files"), Path(r"C:\Program Files (x86)")])
    seen: set[str] = set()
    for root in roots:
        key = str(root).lower()
        if key in seen:
            continue
        seen.add(key)
        for name in ("7z.exe", "7za.exe"):
            candidate = root / "7-Zip" / name
            if candidate.is_file():
                return candidate
    return None


# --------------------------------------------------------------------- SFX detection
def _read_at(handle, offset: int, length: int) -> bytes | None:
    try:
        handle.seek(offset)
        data = handle.read(length)
    except OSError:
        return None
    return data if len(data) == length else None


def _pe_overlay_start(handle, file_length: int) -> int | None:
    if file_length < 64:
        return None
    header = _read_at(handle, 0, 2)
    if header != _MZ:
        return None
    raw = _read_at(handle, 0x3C, 4)
    if raw is None:
        return None
    pe_offset = int.from_bytes(raw, "little", signed=True)
    if pe_offset <= 0 or pe_offset + 24 > file_length:
        return None
    pe_header = _read_at(handle, pe_offset, 24)
    if pe_header is None or pe_header[:4] != _PE_SIGNATURE:
        return None
    number_of_sections = int.from_bytes(pe_header[6:8], "little")
    size_of_optional_header = int.from_bytes(pe_header[20:22], "little")
    if number_of_sections <= 0 or number_of_sections > _MAX_SECTIONS:
        return None
    section_table_offset = pe_offset + 24 + size_of_optional_header
    table_length = number_of_sections * _SECTION_HEADER_SIZE
    if section_table_offset + table_length > file_length:
        return None
    table = _read_at(handle, section_table_offset, table_length)
    if table is None:
        return None
    overlay_start = 0
    for index in range(number_of_sections):
        entry = index * _SECTION_HEADER_SIZE
        size_of_raw_data = int.from_bytes(table[entry + 16 : entry + 20], "little")
        pointer_to_raw_data = int.from_bytes(
            table[entry + 20 : entry + 24], "little"
        )
        if size_of_raw_data == 0 or pointer_to_raw_data == 0:
            continue
        end = pointer_to_raw_data + size_of_raw_data
        if end > overlay_start:
            overlay_start = end
    if overlay_start <= 0 or overlay_start > file_length:
        return None
    return overlay_start


def detect_sfx_payload(path: str | Path) -> tuple[str, int] | None:
    """Return ``(kind, payload_offset)`` when *path* is PE + appended archive.

    Ordinary PE files return ``None`` even though 7-Zip can list their
    sections as if they were an archive.  Never raises.
    """
    try:
        target = Path(path)
        with target.open("rb") as handle:
            try:
                handle.seek(0, os.SEEK_END)
                file_length = handle.tell()
            except OSError:
                return None
            overlay_start = _pe_overlay_start(handle, file_length)
            if overlay_start is None:
                return None
            remaining = file_length - overlay_start
            if remaining <= 0:
                return None
            window_length = int(min(_SECTIONS_SEARCH_BYTES, remaining))
            window = _read_at(handle, overlay_start, window_length)
            if not window:
                return None
            best: tuple[int, int, str] | None = None
            for kind, signature in _SIGNATURES:
                index = window.find(signature)
                if index < 0:
                    continue
                candidate = (index, -len(signature), kind)
                if best is None or candidate < best:
                    best = candidate
            if best is None:
                return None
            index, _neg_len, kind = best
            return kind, overlay_start + index
    except Exception:
        return None


# ---------------------------------------------------------------------- 7-Zip run
def _decode_output(data: bytes | None) -> str:
    if not data:
        return ""
    return data.decode("utf-8", errors="replace")


def classify_7z_failure(
    exit_code: int,
    stdout: str,
    stderr: str,
    *,
    password_supplied: bool = True,
    free_bytes: int | None = None,
) -> ArchiveFailureReason | None:
    """Translate a 7-Zip result into a failure reason (``None`` on success)."""
    if exit_code in (0, 1):
        return None
    combined = f"{stderr}\n{stdout}"
    if "wrong password" in combined.lower():
        return (
            ArchiveFailureReason.WRONG_PASSWORD
            if password_supplied
            else ArchiveFailureReason.CORRUPT
        )
    if "Cannot open the file as archive" in combined:
        return ArchiveFailureReason.NOT_AN_ARCHIVE
    if (
        "Cannot set length for output file" in combined
        or (free_bytes is not None and 0 <= free_bytes < _MINIMUM_FREE_BYTES)
    ):
        return ArchiveFailureReason.DISK_FULL
    if exit_code == 2:
        return ArchiveFailureReason.CORRUPT
    return ArchiveFailureReason.TOOL_FAILED


def _free_bytes(path: Path) -> int | None:
    try:
        probe = path
        while not probe.exists() and probe.parent != probe:
            probe = probe.parent
        return int(shutil.disk_usage(probe).free)
    except OSError:
        return None


def _clear_directory(directory: Path) -> None:
    try:
        children = list(directory.iterdir())
    except OSError:
        return
    for child in children:
        try:
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink()
        except OSError:
            pass


def _dir_has_entries(directory: Path) -> bool:
    try:
        return any(directory.iterdir())
    except OSError:
        return False


def _user_message(reason: ArchiveFailureReason, archive_name: str) -> str:
    if reason is ArchiveFailureReason.WRONG_PASSWORD:
        return (
            f"{archive_name}：安装包使用了不同的解压密码，"
            "请自行解压后把 Mod 文件夹拖入"
        )
    if reason is ArchiveFailureReason.NOT_AN_ARCHIVE:
        return f"{archive_name}：不是可识别的 Mod 安装包"
    if reason is ArchiveFailureReason.DISK_FULL:
        return (
            f"{archive_name}：磁盘空间不足，请清理 Mod 库所在磁盘后重试"
        )
    if reason is ArchiveFailureReason.EMPTY_OUTPUT:
        return f"{archive_name}：压缩包里没有解出任何内容"
    if reason is ArchiveFailureReason.TOOL_FAILED:
        return f"{archive_name}：内置 7-Zip 无法解压该包（可能被杀毒软件拦截）"
    return f"{archive_name}：压缩包可能损坏或不完整，请重新下载"


def _run_7z(archive: Path, work_dir: Path) -> None:
    exe = find_7z()
    if exe is None:
        raise ArchiveExtractionError(
            ArchiveFailureReason.TOOL_FAILED,
            _user_message(ArchiveFailureReason.TOOL_FAILED, archive.name),
            archive=archive,
        )
    args = [
        str(exe),
        "x",
        str(archive),
        f"-o{work_dir}",
        "-y",
        "-sccUTF-8",
        f"-p{ARCHIVE_PASSWORD}",
    ]
    startup_log.log(f"archive-extract: {redact_command(args)}")
    try:
        result = subprocess.run(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=_SEVEN_ZIP_TIMEOUT,
            creationflags=_CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        reason = ArchiveFailureReason.TOOL_FAILED
        startup_log.log(
            f"archive-extract: 7-Zip 超时 archive={archive.name}", "WARNING"
        )
        raise ArchiveExtractionError(
            reason, _user_message(reason, archive.name), archive=archive
        ) from None
    except OSError as exc:
        reason = ArchiveFailureReason.TOOL_FAILED
        startup_log.log(
            f"archive-extract: 7-Zip 启动失败 archive={archive.name}: {exc}",
            "WARNING",
        )
        raise ArchiveExtractionError(
            reason, _user_message(reason, archive.name), archive=archive
        ) from exc
    stdout = _decode_output(result.stdout)
    stderr = _decode_output(result.stderr)
    reason = classify_7z_failure(
        result.returncode,
        stdout,
        stderr,
        password_supplied=True,
        free_bytes=_free_bytes(work_dir),
    )
    if reason is not None:
        startup_log.log(
            f"archive-extract: 7-Zip 失败 archive={archive.name} "
            f"exit={result.returncode} reason={reason.value}",
            "WARNING",
        )
        raise ArchiveExtractionError(
            reason, _user_message(reason, archive.name), archive=archive
        )
    if result.returncode == 1:
        startup_log.log(
            f"archive-extract: 7-Zip 警告 archive={archive.name} exit=1",
            "WARNING",
        )


def _safe_extract_zip(archive: Path, dest: Path) -> tuple[bool, str]:
    """Extract a regular zip (including plain zip renamed .exe) safely.

    Returns (ok, status) where status is ``""``, ``"password"`` or ``"notzip"``.
    """
    try:
        with zipfile.ZipFile(archive) as zf:
            infos = zf.infolist()
            for info in infos:
                name = info.filename
                if not name:
                    continue
                pure = PurePosixPath(name.replace("\\", "/"))
                if pure.is_absolute() or ".." in pure.parts:
                    return False, "notzip"
            encrypted = any(bool(info.flag_bits & 0x1) for info in infos)
            pwd = ARCHIVE_PASSWORD.encode("utf-8") if encrypted else None
            zf.extractall(dest, pwd=pwd)
        return True, ""
    except zipfile.BadZipFile:
        return False, "notzip"
    except RuntimeError:
        return False, "password"
    except (OSError, ValueError, NotImplementedError):
        return False, "notzip"


def extract_archive(archive: Path | str, work_dir: Path | str) -> None:
    """Extract *archive* (zip/rar/7z/self-extracting exe) into *work_dir*.

    Raises :class:`ArchiveExtractionError`; the dropped file is never executed.
    """
    source = Path(archive)
    destination = Path(work_dir)
    destination.mkdir(parents=True, exist_ok=True)
    suffix = source.suffix.lower()
    if suffix not in _ARCHIVE_SUFFIXES and suffix not in _EXE_SUFFIXES:
        raise ArchiveExtractionError(
            ArchiveFailureReason.NOT_AN_ARCHIVE,
            _user_message(ArchiveFailureReason.NOT_AN_ARCHIVE, source.name),
            archive=source,
        )

    if suffix == ".exe":
        ok, zip_status = _safe_extract_zip(source, destination)
        if ok:
            if not _dir_has_entries(destination):
                raise ArchiveExtractionError(
                    ArchiveFailureReason.EMPTY_OUTPUT,
                    _user_message(ArchiveFailureReason.EMPTY_OUTPUT, source.name),
                    archive=source,
                )
            return
        _clear_directory(destination)
        sfx = detect_sfx_payload(source)
        if sfx is None:
            reason = (
                ArchiveFailureReason.WRONG_PASSWORD
                if zip_status == "password"
                else ArchiveFailureReason.NOT_AN_ARCHIVE
            )
            raise ArchiveExtractionError(
                reason, _user_message(reason, source.name), archive=source
            )
        _run_7z(source, destination)
    elif suffix == ".zip":
        ok, _status = _safe_extract_zip(source, destination)
        if ok:
            if not _dir_has_entries(destination):
                raise ArchiveExtractionError(
                    ArchiveFailureReason.EMPTY_OUTPUT,
                    _user_message(ArchiveFailureReason.EMPTY_OUTPUT, source.name),
                    archive=source,
                )
            return
        _clear_directory(destination)
        _run_7z(source, destination)
    else:
        _run_7z(source, destination)

    if not _dir_has_entries(destination):
        raise ArchiveExtractionError(
            ArchiveFailureReason.EMPTY_OUTPUT,
            _user_message(ArchiveFailureReason.EMPTY_OUTPUT, source.name),
            archive=source,
        )


# -------------------------------------------------------------------- temp folders
def resolve_work_root(library_root: Path | str) -> Path:
    """Prefer the Mod library's own volume so cleanup/rename stays cheap."""
    try:
        library = Path(library_root).resolve()
        anchor = library.anchor
        if anchor:
            candidate = Path(anchor) / "WuWaLauncher_TMP"
            candidate.mkdir(parents=True, exist_ok=True)
            if candidate.is_dir():
                return candidate
    except OSError:
        pass
    fallback = Path(tempfile.gettempdir()) / "WuWaLauncher_TMP"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def create_work_dir(library_root: Path | str) -> Path:
    root = resolve_work_root(library_root)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    return Path(tempfile.mkdtemp(prefix=f"wuwa-{stamp}-", dir=str(root)))


def cleanup_work_dir(work_dir: Path | str | None) -> None:
    if not work_dir:
        return
    try:
        shutil.rmtree(work_dir, ignore_errors=True)
    except OSError:
        pass
