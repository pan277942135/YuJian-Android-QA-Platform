"""Systemd supervisor for the existing Android virtual device."""

from __future__ import annotations

import fcntl
import os
import re
import signal
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

from .deployment import (
    DEFAULT_ADB_PATH,
    DEFAULT_ANDROID_SDK_ROOT,
    DEFAULT_AVD_NAME,
    DEFAULT_DEVICE_SERIAL,
    DEFAULT_EMULATOR_PATH,
    validate_android_host,
)


class EmulatorServiceError(RuntimeError):
    pass


@dataclass(frozen=True)
class EmulatorSettings:
    sdk_root: Path
    adb_path: Path
    emulator_path: Path
    avd_name: str
    serial: str
    emulator_home: Path
    boot_timeout: float = 420.0
    poll_interval: float = 2.0
    lock_path: Path = Path("/run/qa-emulator/emulator.lock")
    kvm_path: Path = Path("/dev/kvm")
    check_kvm: bool = True

    @classmethod
    def from_env(cls) -> "EmulatorSettings":
        timeout = int(os.environ.get("QA_RUNNER_EMULATOR_BOOT_TIMEOUT", "420"))
        if not 30 <= timeout <= 900:
            raise ValueError("QA_RUNNER_EMULATOR_BOOT_TIMEOUT must be 30..900 seconds")
        home = Path(os.environ.get("QA_RUNNER_EMULATOR_HOME", str(Path.home())))
        return cls(
            sdk_root=Path(os.environ.get("ANDROID_SDK_ROOT", DEFAULT_ANDROID_SDK_ROOT)),
            adb_path=Path(os.environ.get("QA_RUNNER_ADB", DEFAULT_ADB_PATH)),
            emulator_path=Path(os.environ.get("QA_RUNNER_EMULATOR_BIN", DEFAULT_EMULATOR_PATH)),
            avd_name=os.environ.get("QA_RUNNER_EMULATOR_NAME", DEFAULT_AVD_NAME),
            serial=os.environ.get("QA_RUNNER_DEVICE_SERIAL", DEFAULT_DEVICE_SERIAL),
            emulator_home=home,
            boot_timeout=float(timeout),
            poll_interval=float(os.environ.get("QA_RUNNER_EMULATOR_POLL_SECONDS", "2")),
            lock_path=Path(os.environ.get("QA_RUNNER_EMULATOR_LOCK", "/run/qa-emulator/emulator.lock")),
            kvm_path=Path(os.environ.get("QA_RUNNER_KVM_PATH", "/dev/kvm")),
        )


@dataclass(frozen=True)
class EmulatorProcess:
    pid: int
    uid: int
    argv: tuple[str, ...]
    executable: str


def process_matches_avd(argv: Sequence[str], avd_name: str) -> bool:
    if not argv:
        return False
    for index, argument in enumerate(argv):
        if argument in {"-avd", "-avd_name", "-avd-name"}:
            if index + 1 < len(argv) and argv[index + 1] == avd_name:
                return True
        if argument in {f"-avd={avd_name}", f"-avd_name={avd_name}", f"-avd-name={avd_name}", f"@{avd_name}"}:
            return True
    return False


def find_emulator_processes(
    avd_name: str,
    proc_root: Path = Path("/proc"),
) -> list[EmulatorProcess]:
    found: list[EmulatorProcess] = []
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            argv = tuple(item.decode("utf-8", "replace") for item in (entry / "cmdline").read_bytes().split(b"\0") if item)
            executable_path = Path(os.path.realpath(entry / "exe"))
            executable = executable_path.name
            uid = entry.stat().st_uid
        except (FileNotFoundError, PermissionError, ProcessLookupError, OSError):
            continue
        is_emulator_binary = executable in {"emulator", "emulator64-x86_64", "emulator64-arm"} or executable.startswith("qemu-system-")
        if is_emulator_binary and process_matches_avd(argv, avd_name):
            found.append(EmulatorProcess(int(entry.name), uid, argv, str(executable_path)))
    return found


def _loopback_adb_env() -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key != "QA_RUNNER_TOKEN"}
    env.setdefault("ADB_SERVER_SOCKET", "tcp:127.0.0.1:5037")
    socket_spec = env["ADB_SERVER_SOCKET"]
    if not re.fullmatch(r"tcp:(127\.0\.0\.1|localhost):[0-9]{1,5}", socket_spec):
        raise EmulatorServiceError("ADB_SERVER_SOCKET must point to the loopback ADB server")
    return env


def _default_adb_call(adb_path: Path, serial: str, args: Sequence[str], timeout: float = 10.0) -> str:
    env = _loopback_adb_env()
    result = subprocess.run(
        [str(adb_path), "-s", serial, *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=env,
        timeout=timeout,
        check=False,
    )
    if result.returncode != 0:
        raise EmulatorServiceError("ADB did not report the emulator ready")
    return result.stdout.decode("utf-8", "replace").strip()


def sd_notify(message: str) -> None:
    address = os.environ.get("NOTIFY_SOCKET")
    if not address:
        return
    if address.startswith("@"):
        address = "\0" + address[1:]
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    try:
        sock.connect(address)
        sock.sendall(message.encode("utf-8"))
    finally:
        sock.close()


class EmulatorSupervisor:
    def __init__(
        self,
        settings: EmulatorSettings,
        *,
        popen: Callable[..., subprocess.Popen] = subprocess.Popen,
        adb_call: Callable[[Sequence[str], float], str] | None = None,
        process_finder: Callable[[str], list[EmulatorProcess]] | None = None,
        notifier: Callable[[str], None] = sd_notify,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        current_uid: Callable[[], int] = os.geteuid,
        kvm_access: Callable[[Path], bool] | None = None,
    ) -> None:
        self.settings = settings
        self.popen = popen
        self.adb_call = adb_call or (
            lambda args, timeout: _default_adb_call(settings.adb_path, settings.serial, args, timeout)
        )
        self.process_finder = process_finder or (lambda name: find_emulator_processes(name))
        self.notifier = notifier
        self.clock = clock
        self.sleep = sleep
        self.current_uid = current_uid
        self.kvm_access = kvm_access or self._can_use_kvm
        self.process: subprocess.Popen | None = None
        self.adopted_pid: int | None = None
        self.stop_requested = False

    def _adopted_process_alive(self, pid: int) -> bool:
        expected_root = self.settings.emulator_path.resolve().parent
        for process in self.process_finder(self.settings.avd_name):
            executable = Path(process.executable).resolve()
            same_sdk = executable == self.settings.emulator_path.resolve() or executable.is_relative_to(expected_root)
            if process.pid == pid and process.uid == self.current_uid() and same_sdk:
                return True
        return False

    @staticmethod
    def _can_use_kvm(path: Path) -> bool:
        return path.exists() and os.access(path, os.R_OK | os.W_OK)

    def validate(self) -> None:
        serial_match = re.fullmatch(r"emulator-([0-9]{4,5})", self.settings.serial)
        if not serial_match or int(serial_match.group(1)) % 2:
            raise EmulatorServiceError("QA_RUNNER_DEVICE_SERIAL must use an even emulator port such as emulator-5554")
        try:
            validate_android_host(
                self.settings.sdk_root,
                self.settings.adb_path,
                self.settings.emulator_path,
                self.settings.avd_name,
                self.settings.emulator_home,
                self.settings.kvm_path,
                avd_root=self.settings.emulator_home / ".android" / "avd",
                check_kvm=False,
            )
        except ValueError as exc:
            raise EmulatorServiceError(str(exc)) from exc
        if self.settings.check_kvm and not self.kvm_access(self.settings.kvm_path):
            raise EmulatorServiceError(f"KVM is not readable and writable: {self.settings.kvm_path}")

    def command(self) -> list[str]:
        port = int(self.settings.serial.rsplit("-", 1)[1])
        return [
            str(self.settings.emulator_path),
            "-avd", self.settings.avd_name,
            "-port", str(port),
            "-no-window",
            "-no-audio",
            "-no-boot-anim",
            "-no-snapshot",
            "-gpu", "swiftshader_indirect",
            "-accel", "on",
            "-memory", "4096",
            "-cores", "4",
        ]

    def _emulator_env(self) -> dict[str, str]:
        env = _loopback_adb_env()
        env["HOME"] = str(self.settings.emulator_home)
        env["ANDROID_HOME"] = str(self.settings.sdk_root)
        env["ANDROID_SDK_ROOT"] = str(self.settings.sdk_root)
        env["ANDROID_AVD_HOME"] = str(self.settings.emulator_home / ".android" / "avd")
        return env

    def wait_for_boot(self, process: subprocess.Popen | None = None, pid: int | None = None) -> None:
        deadline = self.clock() + self.settings.boot_timeout
        last_error = None
        while self.clock() < deadline:
            if self.stop_requested:
                raise EmulatorServiceError("Emulator startup was cancelled")
            if process is not None and process.poll() is not None:
                raise EmulatorServiceError("Emulator exited before Android boot completed")
            if pid is not None and not self._adopted_process_alive(pid):
                raise EmulatorServiceError("Emulator exited before Android boot completed")
            try:
                state = self.adb_call(["get-state"], 5.0)
                if state == "device":
                    completed = self.adb_call(["shell", "getprop", "sys.boot_completed"], 5.0)
                    if completed == "1":
                        api_level = self.adb_call(
                            ["shell", "getprop", "ro.build.version.sdk"], 5.0
                        )
                    else:
                        api_level = ""
                else:
                    api_level = ""
            except (OSError, subprocess.SubprocessError, EmulatorServiceError) as exc:
                last_error = exc
            else:
                if api_level:
                    if api_level != "36":
                        raise EmulatorServiceError(
                            f"Android API level is {api_level}; expected API 36"
                        )
                    return
            self.sleep(min(self.settings.poll_interval, max(0.0, deadline - self.clock())))
        detail = f": {last_error}" if last_error else ""
        raise TimeoutError(f"Android sys.boot_completed did not become 1 within {self.settings.boot_timeout:g}s{detail}")

    def start_device(self) -> str:
        self.validate()
        matches = self.process_finder(self.settings.avd_name)
        if len(matches) > 1:
            raise EmulatorServiceError(f"Multiple processes already reference AVD {self.settings.avd_name}; refusing duplicate start")
        if matches:
            existing = matches[0]
            if existing.uid != self.current_uid():
                raise EmulatorServiceError(f"AVD {self.settings.avd_name} is running under a different user; refusing takeover")
            existing_executable = Path(existing.executable).resolve()
            expected_root = self.settings.emulator_path.resolve().parent
            if existing_executable != self.settings.emulator_path.resolve() and not existing_executable.is_relative_to(expected_root):
                raise EmulatorServiceError(f"AVD {self.settings.avd_name} is running from a different Android SDK binary; refusing takeover")
            self.adopted_pid = existing.pid
            self.wait_for_boot(pid=existing.pid)
            return "adopted"
        self.process = self.popen(
            self.command(),
            stdin=subprocess.DEVNULL,
            env=self._emulator_env(),
        )
        try:
            self.wait_for_boot(process=self.process)
        except Exception:
            self._stop_exact_process()
            raise
        return "started"

    def _request_stop(self) -> None:
        try:
            self.adb_call(["emu", "kill"], 10.0)
        except (OSError, subprocess.SubprocessError, EmulatorServiceError):
            self._signal_exact_process(signal.SIGTERM)
        deadline = self.clock() + 45.0
        while self.clock() < deadline:
            if self._target_stopped():
                return
            self.sleep(1.0)
        self._signal_exact_process(signal.SIGKILL)
        if not self._target_stopped():
            raise EmulatorServiceError("Targeted emulator process did not stop")

    def _signal_exact_process(self, sig: int) -> None:
        if self.process is not None and self.process.poll() is None:
            if sig == signal.SIGTERM:
                self.process.terminate()
            else:
                self.process.kill()
        elif self.adopted_pid is not None and self._adopted_process_alive(self.adopted_pid):
            os.kill(self.adopted_pid, sig)

    def _stop_exact_process(self) -> None:
        try:
            self._request_stop()
        except (EmulatorServiceError, OSError):
            self._signal_exact_process(signal.SIGKILL)

    def _target_stopped(self) -> bool:
        if self.process is not None:
            return self.process.poll() is not None
        return self.adopted_pid is None or not self._adopted_process_alive(self.adopted_pid)

    def _monitor(self) -> None:
        while not self.stop_requested:
            if self.process is not None and self.process.poll() is not None:
                raise EmulatorServiceError("Emulator process exited unexpectedly")
            if self.adopted_pid is not None and not self._adopted_process_alive(self.adopted_pid):
                raise EmulatorServiceError("Adopted emulator process exited unexpectedly")
            self.sleep(1.0)

    def run(self) -> int:
        self.settings.lock_path.parent.mkdir(parents=True, exist_ok=True)
        with self.settings.lock_path.open("a", encoding="utf-8") as lock:
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise EmulatorServiceError("Another emulator supervisor is already active") from exc

            previous_term = signal.signal(signal.SIGTERM, self._on_term)
            previous_int = signal.signal(signal.SIGINT, self._on_term)
            try:
                mode = self.start_device()
                mode_label = mode.upper()
                print(f"emulator_management_mode={mode_label}", flush=True)
                self.notifier(
                    f"READY=1\nSTATUS=Android boot complete (emulator_management_mode={mode_label})"
                )
                self._monitor()
                return 0 if self.stop_requested else 1
            except EmulatorServiceError as exc:
                if self.stop_requested:
                    return 0
                print(f"ERROR: {exc}", file=sys.stderr, flush=True)
                return 1
            except TimeoutError as exc:
                if self.stop_requested:
                    return 0
                print(f"ERROR: {exc}", file=sys.stderr, flush=True)
                return 1
            finally:
                if self.stop_requested:
                    self.notifier("STOPPING=1\nSTATUS=Stopping the configured emulator")
                    try:
                        self._request_stop()
                    except (EmulatorServiceError, OSError) as exc:
                        print(f"ERROR: controlled emulator stop failed: {exc}", file=sys.stderr, flush=True)
                signal.signal(signal.SIGTERM, previous_term)
                signal.signal(signal.SIGINT, previous_int)

    def _on_term(self, _signum: int, _frame: object) -> None:
        self.stop_requested = True


def main() -> int:
    try:
        settings = EmulatorSettings.from_env()
        supervisor = EmulatorSupervisor(settings)
        return supervisor.run()
    except (ValueError, OSError, EmulatorServiceError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
