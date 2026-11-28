from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from .win32 import set_readonly

_SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")
_KEY_RE = re.compile(r"^\s*([^=;#]+?)\s*=")


def _decode_bytes(data: bytes) -> tuple[str, str, bool]:
    if data.startswith(b"\xff\xfe"):
        return data.decode("utf-16-le").lstrip("﻿"), "utf-16-le", True
    if data.startswith(b"\xfe\xff"):
        return data.decode("utf-16-be").lstrip("﻿"), "utf-16-be", True
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig").lstrip("﻿"), "utf-8-sig", True

    if b"\x00" in data[:256]:
        try:
            return data.decode("utf-16-le"), "utf-16-le", False
        except UnicodeDecodeError:
            pass

    for encoding in ("utf-8", "gbk", "cp1252"):
        try:
            return data.decode(encoding), encoding, False
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace"), "utf-8", False


def _encode_text(text: str, encoding: str, has_bom: bool) -> bytes:
    if encoding == "utf-8-sig":
        return text.encode("utf-8-sig")
    payload = text.encode(encoding, errors="replace")
    if has_bom:
        if encoding == "utf-16-le":
            return b"\xff\xfe" + payload
        if encoding == "utf-16-be":
            return b"\xfe\xff" + payload
    return payload


@dataclass
class IniDocument:
    path: Path
    lines: list[str] = field(default_factory=list)
    encoding: str = "utf-8"
    has_bom: bool = False
    newline: str = "\r\n"
    trailing_newline: bool = True

    @classmethod
    def load(
        cls,
        path: Path | str,
        force_encoding: str | None = None,
        force_bom: bool | None = None,
    ) -> "IniDocument":
        target = Path(path)
        if not target.is_file():
            return cls(
                path=target,
                lines=[],
                encoding=force_encoding or "utf-8",
                has_bom=bool(force_bom),
                newline="\r\n",
                trailing_newline=True,
            )
        text, encoding, has_bom = _decode_bytes(target.read_bytes())
        if force_encoding:
            encoding = force_encoding
        if force_bom is not None:
            has_bom = force_bom
        newline = "\r\n" if "\r\n" in text else "\n"
        trailing = text.endswith(("\n", "\r"))
        return cls(
            path=target,
            lines=text.splitlines(),
            encoding=encoding,
            has_bom=has_bom,
            newline=newline,
            trailing_newline=trailing,
        )

    def _find_section(self, section: str) -> tuple[int | None, int]:
        target = section.strip().lower()
        header_index: int | None = None
        for index, line in enumerate(self.lines):
            match = _SECTION_RE.match(line)
            if not match:
                continue
            if header_index is not None:
                return header_index, index
            if match.group(1).strip().lower() == target:
                header_index = index
        if header_index is None:
            return None, len(self.lines)
        return header_index, len(self.lines)

    def get(self, section: str, key: str, default: str = "") -> str:
        header_index, end_index = self._find_section(section)
        if header_index is None:
            return default
        target = key.strip().lower()
        for line in self.lines[header_index + 1 : end_index]:
            match = _KEY_RE.match(line)
            if match and match.group(1).strip().lower() == target:
                return line.split("=", 1)[1].strip()
        return default

    def upsert(self, section: str, values: dict[str, object]) -> None:
        header_index, end_index = self._find_section(section)
        if header_index is None:
            if self.lines and self.lines[-1].strip():
                self.lines.append("")
            self.lines.append(f"[{section}]")
            for key, value in values.items():
                self.lines.append(f"{key}={value}")
            self.trailing_newline = True
            return

        for key, value in values.items():
            target = key.strip().lower()
            replaced = False
            for index in range(header_index + 1, end_index):
                match = _KEY_RE.match(self.lines[index])
                if match and match.group(1).strip().lower() == target:
                    self.lines[index] = f"{key}={value}"
                    replaced = True
                    break
            if not replaced:
                self.lines.insert(end_index, f"{key}={value}")
                end_index += 1

    def save(self) -> None:
        text = self.newline.join(self.lines)
        if self.trailing_newline and self.lines:
            text += self.newline
        payload = _encode_text(text, self.encoding, self.has_bom)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            set_readonly(self.path, False)
        handle = tempfile.NamedTemporaryFile(
            "wb",
            dir=str(self.path.parent),
            prefix=f".{self.path.name}-",
            suffix=".tmp",
            delete=False,
        )
        temp_path = Path(handle.name)
        try:
            with handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self.path)
        finally:
            if temp_path.exists():
                try:
                    temp_path.unlink()
                except OSError:
                    pass


class IniManager:
    @staticmethod
    def upsert_file(
        path: Path | str,
        section: str,
        values: dict[str, object],
        force_encoding: str | None = None,
        force_bom: bool | None = None,
    ) -> IniDocument:
        document = IniDocument.load(path, force_encoding, force_bom)
        document.upsert(section, values)
        document.save()
        return document

    @staticmethod
    def read_value(path: Path | str, section: str, key: str, default: str = "") -> str:
        return IniDocument.load(path).get(section, key, default)
