"""鸣潮把 ``Client.log`` 逐字节混淆后落盘。

3.8.x 客户端实测的规则是无状态、逐字节的：

    plain = cipher ^ 0xA5
    if plain & 1:
        plain ^= 0x4A

等价写法：明文为偶数时密文 = 明文 ^ 0xA5，为奇数时 ^ 0xEF。整份文件解出来
是带 BOM 的 UTF-8，中文行完整（``热更完成``、``未能正确找到AtlasTexture``）。

诊断包以前原样带走 ``Client.log``，结果是任何文本工具都看不出游戏为什么
崩。这里统一提供解码、读取和「图集缺失型崩溃」判定，Overtone 的自动换档和
诊断包导出都复用同一份实现。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

_XOR = 0xA5
_FLIP = 0x4A

FATAL_MARKER = "EXCEPTION_ACCESS_VIOLATION"
ATLAS_MARKER = "未能正确找到AtlasTexture"
PREFAB_MARKER = "__LoadPrefabWithAsset_Internal"

_STAMP = re.compile(r"^\[(\d{4}\.\d{2}\.\d{2}-\d{2}\.\d{2}\.\d{2}):(\d{3})\]")
_LOG_START = re.compile(
    r"Log file open, \[(\d{4}\.\d{2}\.\d{2}-\d{2}\.\d{2}\.\d{2})\]"
)
_STAMP_FORMAT = "%Y.%m.%d-%H.%M.%S"


def _parse_stamp(value: str, millis: str | None = None) -> datetime | None:
    try:
        moment = datetime.strptime(value, _STAMP_FORMAT)
    except ValueError:
        return None
    if millis:
        try:
            return moment.replace(microsecond=int(millis) * 1000)
        except ValueError:
            return moment
    return moment


def decode_kuro_log(data: bytes) -> bytes:
    """Decode one obfuscated Wuthering Waves log blob."""
    out = bytearray(len(data))
    for index, value in enumerate(data):
        plain = value ^ _XOR
        if plain & 1:
            plain ^= _FLIP
        out[index] = plain
    return bytes(out)


def _printable_ratio(data: bytes) -> float:
    if not data:
        return 0.0
    good = sum(
        1 for value in data if 0x20 <= value < 0x7F or value in (0x09, 0x0A, 0x0D)
    )
    return good / len(data)


def looks_obfuscated(data: bytes) -> bool:
    """True when the bytes are the game's rotated form rather than plain text.

    The head must decode to mostly printable text while the raw head is not,
    so a plain log (with or without BOM, including a tail slice) is never
    decoded twice.
    """
    if not data:
        return False
    head = data[:256]
    if _printable_ratio(head) >= 0.6:
        return False
    decoded = decode_kuro_log(head)
    if decoded.startswith(b"\xef\xbb\xbf"):
        return True
    return _printable_ratio(decoded) >= 0.9


def read_kuro_log(path: Path | str) -> str:
    """Read ``Client.log`` (obfuscated or not) as UTF-8 text."""
    data = Path(path).read_bytes()
    if looks_obfuscated(data):
        data = decode_kuro_log(data)
    return data.decode("utf-8", "replace")


def client_log_path(game_root: Path | str) -> Path:
    return Path(game_root) / "Client" / "Saved" / "Logs" / "Client.log"


def is_kuro_game_log(name: str) -> bool:
    """``Client.log`` / ``Client-backup-*.log`` under ``Client/Saved/Logs``."""
    lowered = (name or "").lower()
    return lowered == "client.log" or (
        lowered.startswith("client-backup") and lowered.endswith(".log")
    )


@dataclass(frozen=True)
class TierAssetCrash:
    """What the game said the last time it died on a missing atlas."""

    fatal: str = ""
    atlas: str = ""
    prefab: str = ""
    when: str = ""
    started: str = ""
    elapsed_s: float | None = None

    def summary(self) -> str:
        bits = [f"fatal={self.fatal.strip() or '-'}"]
        if self.atlas:
            bits.append(f"atlas={self.atlas.split('/')[-1].strip() or '-'}")
        if self.elapsed_s is not None:
            bits.append(f"after={self.elapsed_s:.0f}s")
        elif self.when:
            bits.append(f"when={self.when}")
        return " ".join(bits)


def detect_tier_asset_crash(text: str) -> TierAssetCrash | None:
    """Recognise the UI-atlas crash we can work around by changing tier.

    Requires the access violation *and* either the missing-atlas line or the
    prefab entry point, so unrelated crashes never trigger a relaunch.  When
    the log carries timestamps, ``elapsed_s`` says how long after the game
    started it died — the dialog can sit on screen far longer than that.
    """
    fatal = atlas = prefab = when = started = ""
    fatal_at: datetime | None = None
    started_at: datetime | None = None
    for line in text.splitlines():
        if not started:
            match = _LOG_START.search(line)
            if match:
                started = match.group(1)
                started_at = _parse_stamp(started)
        if FATAL_MARKER in line:
            fatal = line.strip()
            stamp = _STAMP.match(line)
            if stamp:
                when = f"{stamp.group(1)}:{stamp.group(2)}"
                fatal_at = _parse_stamp(stamp.group(1), stamp.group(2))
        elif ATLAS_MARKER in line:
            atlas = line.strip()
        elif PREFAB_MARKER in line:
            prefab = line.strip()
    if not fatal or not (atlas or prefab):
        return None
    elapsed: float | None = None
    if fatal_at is not None and started_at is not None:
        elapsed = (fatal_at - started_at).total_seconds()
    return TierAssetCrash(
        fatal=fatal,
        atlas=atlas,
        prefab=prefab,
        when=when,
        started=started,
        elapsed_s=elapsed,
    )
