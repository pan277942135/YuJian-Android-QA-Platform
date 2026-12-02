"""Deployment-time Android SDK and systemd environment helpers."""

from __future__ import annotations

import os
import re
import stat
import tempfile
from pathlib import Path
from typing import Mapping, Iterable


DEFAULT_ANDROID_SDK_ROOT = "/opt/android-sdk"
DEFAULT_ADB_PATH = "/opt/android-sdk/platform-tools/adb"
DEFAULT_EMULATOR_PATH = "/opt/android-sdk/emulator/emulator"
DEFAULT_AVD_NAME = "AIOrb_API36_Pixel2"
DEFAULT_EMULATOR_USER = "cggmumu"
DEFAULT_DEVICE_SERIAL = "emulator-5554"
_ENV_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _require_absolute_executable(path: str | Path, label: str) -> Path:
    executable = Path(path)
    if not executable.is_absolute():
        raise ValueError(f"{label} must be an absolute path")
    if not executable.is_file() or not os.access(executable, os.X_OK):
        raise ValueError(f"{label} is missing or not executable: {executable}")
    return executable


def validate_android_host(
    sdk_root: str | Path,
    adb_path: str | Path,
    emulator_path: str | Path,
    avd_name: str,
    emulator_home: str | Path,
    kvm_path: str | Path = "/dev/kvm",
    *,
    avd_root: str | Path | None = None,
    check_kvm: bool = True,
) -> tuple[Path, Path, Path]:
    """Validate existing Android binaries, AVD metadata, and optional KVM access."""
    sdk = Path(sdk_root)
    home = Path(emulator_home)
    if not sdk.is_absolute() or not sdk.is_dir():
        raise ValueError(f"Android SDK root is missing or not absolute: {sdk}")
    adb = _require_absolute_executable(adb_path, "ADB executable")
    emulator = _require_absolute_executable(emulator_path, "Emulator executable")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", avd_name):
        raise ValueError("AVD name contains unsupported characters")
    if not home.is_absolute() or not home.is_dir():
        raise ValueError(f"Emulator home is missing or not absolute: {home}")
    avd_root = Path(avd_root) if avd_root is not None else Path(os.environ.get("ANDROID_AVD_HOME", home / ".android" / "avd"))
    if not avd_root.is_absolute():
        raise ValueError("ANDROID_AVD_HOME must be an absolute path")
    avd_ini = avd_root / f"{avd_name}.ini"
    avd_config = avd_root / f"{avd_name}.avd" / "config.ini"
    if not avd_ini.is_file() or not avd_config.is_file():
        raise ValueError(f"Existing AVD metadata is missing for {avd_name}: {avd_root}")
    if check_kvm:
        kvm = Path(kvm_path)
        if not kvm.exists() or not os.access(kvm, os.R_OK | os.W_OK):
            raise ValueError(f"KVM is not readable and writable: {kvm}")
    return sdk, adb, emulator


def _parse_assignment(line: str) -> tuple[str, str] | None:
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None
    if "=" not in stripped:
        raise ValueError("Environment file contains a malformed assignment")
    key, value = stripped.split("=", 1)
    if not _ENV_KEY.fullmatch(key):
        raise ValueError("Environment file contains an invalid variable name")
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] == '"':
        value = value[1:-1].replace(r'\"', '"').replace(r"\\", "\\")
    elif len(value) >= 2 and value[0] == value[-1] == "'":
        value = value[1:-1]
    return key, value


def read_env_file(env_file: str | Path) -> dict[str, str]:
    path = Path(env_file)
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise ValueError(f"Environment file must be an absolute regular file: {path}")
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        parsed = _parse_assignment(line)
        if parsed is None:
            continue
        key, value = parsed
        if key in values:
            raise ValueError(f"Environment file contains duplicate key: {key}")
        values[key] = value
    return values


def _format_assignment(key: str, value: str) -> str:
    if not _ENV_KEY.fullmatch(key):
        raise ValueError(f"Invalid environment key: {key}")
    if "\n" in value or "\r" in value or "\x00" in value:
        raise ValueError(f"Invalid newline or NUL in value for {key}")
    if value and not re.search(r"[\s#\"'\\]", value):
        return f"{key}={value}"
    escaped = value.replace("\\", "\\\\").replace('"', r'\"')
    return f'{key}="{escaped}"'


def merge_env_defaults(
    env_file: str | Path,
    defaults: Mapping[str, str],
    *,
    replace_empty: Iterable[str] = (),
) -> bool:
    """Atomically add missing defaults while preserving existing non-empty settings."""
    path = Path(env_file)
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise ValueError(f"Environment file must be an absolute regular file: {path}")
    st = path.stat()
    if not stat.S_ISREG(st.st_mode):
        raise ValueError(f"Environment file is not regular: {path}")
    content = path.read_text(encoding="utf-8")
    lines = content.splitlines()
    assignments: dict[str, tuple[int, str]] = {}
    for index, line in enumerate(lines):
        parsed = _parse_assignment(line)
        if parsed is None:
            continue
        key, value = parsed
        if key in assignments:
            raise ValueError(f"Environment file contains duplicate key: {key}")
        assignments[key] = (index, value)

    changed = False
    replace_empty = set(replace_empty)
    for key, value in defaults.items():
        if key not in assignments:
            lines.append(_format_assignment(key, value))
            changed = True
            continue
        index, existing = assignments[key]
        if not existing and key in replace_empty and value:
            lines[index] = _format_assignment(key, value)
            changed = True
    if not changed:
        return False

    updated = "\n".join(lines) + ("\n" if content.endswith("\n") or lines else "")
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as output:
            output.write(updated)
            output.flush()
            os.fsync(output.fileno())
        os.chmod(temp_name, stat.S_IMODE(st.st_mode))
        if os.geteuid() == 0:
            os.chown(temp_name, st.st_uid, st.st_gid)
        os.replace(temp_name, path)
        dir_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
    return True
