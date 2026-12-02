"""Small, shell-free ADB client for one configured Android emulator."""

from __future__ import annotations

import os
import re
import selectors
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

from .errors import AdbCommandError, AdbTimeoutError


class AdbClient:
    def __init__(self, adb_path: str, upload_dir: Path, server_probe: Callable[[], None] | None = None):
        if not Path(adb_path).is_absolute():
            raise ValueError("ADB executable path must be absolute")
        self.adb_path = str(adb_path)
        self.upload_dir = Path(upload_dir)
        self.upload_dir.mkdir(parents=True, exist_ok=True, mode=0o750)
        self.server_probe = server_probe or self._probe_local_server

    @staticmethod
    def _probe_local_server() -> None:
        socket_spec = os.environ.get("ADB_SERVER_SOCKET", "tcp:127.0.0.1:5037")
        match = re.fullmatch(r"tcp:(127\.0\.0\.1|localhost):([0-9]{1,5})", socket_spec)
        if not match or int(match.group(2)) not in range(1, 65536):
            raise AdbCommandError("ADB_SERVER_SOCKET must target the loopback ADB server")
        try:
            with socket.create_connection((match.group(1), int(match.group(2))), timeout=0.5):
                pass
        except OSError as exc:
            raise AdbCommandError("ADB server is unavailable on loopback; check qa-adb-server.service") from exc

    @staticmethod
    def _child_env() -> dict[str, str]:
        # The bearer token belongs to the HTTP server, never to child processes.
        env = {key: value for key, value in os.environ.items() if key != "QA_RUNNER_TOKEN"}
        env.setdefault("ADB_SERVER_SOCKET", "tcp:127.0.0.1:5037")
        return env

    def _run(self, args: list[str], timeout: float = 30.0, max_output_bytes: int = 8 * 1024 * 1024) -> bytes:
        self.server_probe()
        process = None
        selector = selectors.DefaultSelector()
        output = bytearray()
        try:
            process = subprocess.Popen(
                [self.adb_path, *args],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=self._child_env(),
            )
            if process.stdout is None:
                raise AdbCommandError("Unable to read ADB output")
            selector.register(process.stdout, selectors.EVENT_READ)
            deadline = time.monotonic() + timeout
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise AdbTimeoutError("ADB command timed out")
                block = os.read(process.stdout.fileno(), 64 * 1024)
                if not block:
                    break
                if len(output) + len(block) > max_output_bytes:
                    raise AdbCommandError("ADB output exceeded the configured limit")
                output.extend(block)
            remaining = max(0.1, deadline - time.monotonic())
            try:
                return_code = process.wait(timeout=remaining)
            except subprocess.TimeoutExpired as exc:
                raise AdbTimeoutError("ADB command timed out") from exc
            if return_code != 0:
                raise AdbCommandError("ADB command failed")
            return bytes(output)
        except OSError as exc:
            raise AdbCommandError("ADB command could not be started") from exc
        finally:
            selector.close()
            if process is not None and process.stdout is not None:
                process.stdout.close()
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=1)

    def devices(self) -> list[dict[str, Any]]:
        output = self._run(["devices", "-l"], timeout=10, max_output_bytes=1024 * 1024).decode("utf-8", errors="replace")
        devices: list[dict[str, Any]] = []
        for line in output.splitlines()[1:]:
            line = line.strip()
            if not line:
                continue
            parts = line.split()
            if len(parts) < 2:
                continue
            attributes: dict[str, str] = {}
            for part in parts[2:]:
                if ":" in part:
                    key, value = part.split(":", 1)
                    attributes[key] = value
            devices.append({"serial": parts[0], "state": parts[1], "attributes": attributes})
        return devices

    def get_property(self, serial: str, name: str) -> str:
        if not re.fullmatch(r"ro\.[a-zA-Z0-9_.]+", name):
            raise ValueError("invalid Android property name")
        value = self._run(["-s", serial, "shell", "getprop", name], timeout=10, max_output_bytes=64 * 1024)
        return value.decode("utf-8", errors="replace").strip()

    def logcat(self, serial: str, lines: int) -> bytes:
        return self._run(["-s", serial, "logcat", "-d", "-t", str(lines)], timeout=30, max_output_bytes=5 * 1024 * 1024)

    def screenshot(self, serial: str) -> bytes:
        image = self._run(["-s", serial, "exec-out", "screencap", "-p"], timeout=30, max_output_bytes=32 * 1024 * 1024)
        if not image.startswith(b"\x89PNG\r\n\x1a\n"):
            raise AdbCommandError("Emulator returned an invalid screenshot")
        return image

    def install(self, serial: str, apk_path: Path) -> None:
        output = self._run(["-s", serial, "install", "-r", "-t", str(apk_path)], timeout=180, max_output_bytes=1024 * 1024)
        if b"Success" not in output:
            raise AdbCommandError("Android did not confirm APK installation")

    def start_app(self, serial: str, package: str, activity: str | None) -> None:
        if activity:
            component_activity = activity if activity.startswith(".") or activity.startswith(package + ".") else f".{activity}"
            output = self._run(["-s", serial, "shell", "am", "start", "-n", f"{package}/{component_activity}"], timeout=30)
        else:
            output = self._run(
                ["-s", serial, "shell", "monkey", "-p", package, "-c", "android.intent.category.LAUNCHER", "1"],
                timeout=30,
            )
        if re.search(rb"(?im)^(?:error(?:\s|:)|exception|monkey aborted)|no activities found", output):
            raise AdbCommandError("Android did not confirm app launch")

    def stop_app(self, serial: str, package: str) -> None:
        self._run(["-s", serial, "shell", "am", "force-stop", package], timeout=30)

    def start_recording(self, serial: str, remote_path: str) -> subprocess.Popen[bytes]:
        self.server_probe()
        process = subprocess.Popen(
            [self.adb_path, "-s", serial, "shell", "screenrecord", "--time-limit", "180", "--bit-rate", "8000000", remote_path],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=self._child_env(),
        )
        time.sleep(0.25)
        if process.poll() is not None:
            raise AdbCommandError("Emulator did not start screen recording")
        return process

    def stop_recording(self, serial: str, remote_path: str, process: subprocess.Popen[bytes]) -> bytes:
        stop_script = 'p=$(pidof screenrecord); [ -n "$p" ] && kill -INT $p'
        try:
            self._run(["-s", serial, "shell", "sh", "-c", stop_script], timeout=15)
        except AdbCommandError:
            # A screenrecord process that already hit its hard time limit may be gone.
            if process.poll() is None:
                raise
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired as exc:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)
            raise AdbTimeoutError("Screen recording did not stop cleanly") from exc

        handle = tempfile.NamedTemporaryFile(prefix="recording-", suffix=".mp4", dir=self.upload_dir, delete=False)
        local_path = Path(handle.name)
        handle.close()
        try:
            self._run(["-s", serial, "pull", remote_path, str(local_path)], timeout=60)
            if local_path.stat().st_size > 256 * 1024 * 1024:
                raise AdbCommandError("Screen recording exceeded the 256 MiB size limit")
            data = local_path.read_bytes()
            if len(data) < 12 or data[4:8] != b"ftyp":
                raise AdbCommandError("Emulator returned an invalid MP4 recording")
            return data
        finally:
            local_path.unlink(missing_ok=True)
            try:
                self._run(["-s", serial, "shell", "rm", "-f", remote_path], timeout=10)
            except AdbCommandError:
                pass
