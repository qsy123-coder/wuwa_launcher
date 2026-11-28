from __future__ import annotations

import base64
import getpass
import os
from pathlib import Path

from .errors import AppError, ErrorCode


def _require_crypto():
    try:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
    except ImportError as exc:  # pragma: no cover - packaging guard
        raise AppError(
            ErrorCode.XXMI_SIGN_FAILED,
            "缺少 cryptography 组件，无法生成 XXMI 签名",
            hint="使用完整便携包，或安装 cryptography",
        ) from exc
    return hashes, serialization, ec


def login_name() -> str:
    try:
        return os.getlogin()
    except OSError:
        return getpass.getuser()


def _encode(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _decode(text: str) -> bytes:
    return base64.b64decode(text)


def generate_key_pair(security_dir: Path) -> tuple[Path, Path]:
    hashes, serialization, ec = _require_crypto()
    security_dir.mkdir(parents=True, exist_ok=True)
    private_key = ec.generate_private_key(ec.SECP384R1())
    public_key = private_key.public_key()
    private_der = private_key.private_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public_der = public_key.public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    private_path = security_dir / "private_key.der"
    public_path = security_dir / "public_key.der"
    private_path.write_text(_encode(private_der), encoding="ascii")
    public_path.write_text(_encode(public_der), encoding="ascii")
    return private_path, public_path


def load_private_key(path: Path):
    _, serialization, _ = _require_crypto()
    return serialization.load_der_private_key(_decode(path.read_text(encoding="ascii")), password=None)


def load_public_key(path: Path):
    _, serialization, _ = _require_crypto()
    return serialization.load_der_public_key(_decode(path.read_text(encoding="ascii")))


def sign(private_key_path: Path, data: bytes) -> str:
    hashes, _, ec = _require_crypto()
    key = load_private_key(private_key_path)
    return _encode(key.sign(data, ec.ECDSA(hashes.SHA256())))


def verify(public_key_path: Path, signature: str, data: bytes) -> bool:
    hashes, _, ec = _require_crypto()
    try:
        key = load_public_key(public_key_path)
        key.verify(_decode(signature), data, ec.ECDSA(hashes.SHA256()))
        return True
    except Exception:
        return False


def ensure_user_key_pair(security_dir: Path) -> tuple[Path, Path]:
    private_path = security_dir / "private_key.der"
    public_path = security_dir / "public_key.der"
    if private_path.is_file() and public_path.is_file():
        try:
            load_private_key(private_path)
            load_public_key(public_path)
            return private_path, public_path
        except Exception:
            pass
    return generate_key_pair(security_dir)


def normalize_extra_libraries(config: dict, xxmi_root: Path) -> bool:
    """Remove the importer's own d3d11.dll from XXMI extra libraries.

    XXMI injects the importer DLL itself. Listing the same d3d11.dll again
    makes Direct Mode fail with "注入额外库 ... d3d11.dll 失败" and the game
    aborts with 1114. ReShade's d3d12.dll stays.
    """
    importer = (
        config.setdefault("Importers", {})
        .setdefault("WWMI", {})
        .setdefault("Importer", {})
    )
    raw = str(importer.get("extra_libraries", "") or "")
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    main = (Path(xxmi_root) / "WWMI" / "d3d11.dll").resolve()
    kept: list[str] = []
    for line in lines:
        try:
            resolved = Path(line).resolve()
        except OSError:
            resolved = Path(line)
        if resolved == main:
            continue
        if resolved.name.lower() == "d3d11.dll" and resolved.parent == main.parent:
            continue
        kept.append(line)
    if kept == lines and raw:
        security = config.get("Security", {})
        public = Path(xxmi_root) / "Resources" / "Security" / "public_key.der"
        signature = str(importer.get("extra_libraries_signature", "") or "")
        if public.is_file() and signature and verify(public, signature, raw.encode("utf-8")):
            return False
    sign_config_values(
        config,
        Path(xxmi_root) / "Resources" / "Security",
        "\n".join(kept),
    )
    return True


def sign_config_values(
    config: dict,
    security_dir: Path,
    extra_libraries: str,
    user: str | None = None,
) -> dict:
    """Fill exactly the signatures XXMI's AppConfigSecurity validates."""
    private_path, _ = ensure_user_key_pair(security_dir)
    login = user or login_name()

    security = config.setdefault("Security", {})
    security["user_signature"] = sign(private_path, login.encode("utf-8"))

    importers = config.setdefault("Importers", {})
    wwmi = importers.setdefault("WWMI", {})
    importer = wwmi.setdefault("Importer", {})
    importer["extra_libraries_enabled"] = True
    importer["extra_libraries"] = extra_libraries
    importer["extra_libraries_signature"] = sign(
        private_path, extra_libraries.encode("utf-8")
    )
    importer["deployed_migoto_signatures"] = {}
    return config
