from __future__ import annotations

import configparser
import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from qa_runner.deployment import (
    DEFAULT_ADB_PATH,
    DEFAULT_ANDROID_SDK_ROOT,
    DEFAULT_AVD_NAME,
    DEFAULT_EMULATOR_PATH,
    merge_env_defaults,
    validate_android_host,
)
from qa_runner.emulator_service import (
    EmulatorServiceError,
    EmulatorProcess,
    EmulatorSettings,
    EmulatorSupervisor,
    process_matches_avd,
)


def make_android_tree(root: Path) -> tuple[Path, Path, Path, Path, Path]:
    sdk = root / "android-sdk"
    adb = sdk / "platform-tools" / "adb"
    emulator = sdk / "emulator" / "emulator"
    adb.parent.mkdir(parents=True)
    emulator.parent.mkdir(parents=True)
    adb.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    emulator.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    adb.chmod(0o755)
    emulator.chmod(0o755)
    home = root / "cggmumu"
    avd_root = home / ".android" / "avd"
    (avd_root / f"{DEFAULT_AVD_NAME}.avd").mkdir(parents=True)
    (avd_root / f"{DEFAULT_AVD_NAME}.ini").write_text("path=avd\n", encoding="utf-8")
    (avd_root / f"{DEFAULT_AVD_NAME}.avd" / "config.ini").write_text("abi.type=x86_64\n", encoding="utf-8")
    return sdk, adb, emulator, home, avd_root


class FakeClock:
    def __init__(self) -> None:
        self.value = 0.0

    def now(self) -> float:
        return self.value

    def sleep(self, seconds: float) -> None:
        self.value += seconds


class FakeProcess:
    next_pid = 2000

    def __init__(self, *_args, **_kwargs) -> None:
        self.pid = FakeProcess.next_pid
        FakeProcess.next_pid += 1
        self.returncode = None
        self.terminated = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = 0

    def kill(self):
        self.terminated = True
        self.returncode = -9

    def wait(self, timeout=None):
        return self.returncode


class DeploymentTests(unittest.TestCase):
    def test_real_gcp_sdk_and_avd_defaults_are_explicit(self):
        self.assertEqual(DEFAULT_ANDROID_SDK_ROOT, "/opt/android-sdk")
        self.assertEqual(DEFAULT_ADB_PATH, "/opt/android-sdk/platform-tools/adb")
        self.assertEqual(DEFAULT_EMULATOR_PATH, "/opt/android-sdk/emulator/emulator")
        self.assertEqual(DEFAULT_AVD_NAME, "AIOrb_API36_Pixel2")

    def test_missing_sdk_path_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaisesRegex(ValueError, "SDK root is missing"):
                validate_android_host(
                    root / "absent-sdk",
                    root / "adb",
                    root / "emulator",
                    DEFAULT_AVD_NAME,
                    root,
                    check_kvm=False,
                )

    def test_missing_sdk_binary_or_avd_metadata_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sdk, adb, emulator, home, avd_root = make_android_tree(root)
            adb.unlink()
            with self.assertRaisesRegex(ValueError, "ADB executable is missing"):
                validate_android_host(sdk, adb, emulator, DEFAULT_AVD_NAME, home, avd_root=avd_root, check_kvm=False)
            adb.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            adb.chmod(0o755)
            (avd_root / f"{DEFAULT_AVD_NAME}.ini").unlink()
            with self.assertRaisesRegex(ValueError, "Existing AVD metadata is missing"):
                validate_android_host(sdk, adb, emulator, DEFAULT_AVD_NAME, home, avd_root=avd_root, check_kvm=False)

    def test_environment_defaults_merge_idempotently_and_preserve_custom_path_and_token(self):
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / "runner.env"
            token = "s" * 64
            env_file.write_text(f"QA_RUNNER_TOKEN={token}\nQA_RUNNER_ADB=/custom/android/adb\n", encoding="utf-8")
            env_file.chmod(0o640)
            defaults = {
                "QA_RUNNER_ADB": DEFAULT_ADB_PATH,
                "QA_RUNNER_DEVICE_SERIAL": "emulator-5554",
                "QA_RUNNER_EMULATOR_NAME": DEFAULT_AVD_NAME,
            }
            self.assertTrue(merge_env_defaults(env_file, defaults))
            self.assertFalse(merge_env_defaults(env_file, defaults))
            content = env_file.read_text(encoding="utf-8")
            self.assertIn(f"QA_RUNNER_TOKEN={token}\n", content)
            self.assertIn("QA_RUNNER_ADB=/custom/android/adb\n", content)
            self.assertEqual(env_file.stat().st_mode & 0o777, 0o640)

    def test_environment_merge_rejects_duplicate_keys_without_rewriting(self):
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / "settings.env"
            original = "QA_RUNNER_ADB=/one/adb\nQA_RUNNER_ADB=/two/adb\n"
            env_file.write_text(original, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate key"):
                merge_env_defaults(env_file, {"QA_RUNNER_DEVICE_SERIAL": "emulator-5554"})
            self.assertEqual(env_file.read_text(encoding="utf-8"), original)

    def test_emulator_not_started_is_started_and_boot_completion_is_waited_for(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sdk, adb, emulator, home, _avd_root = make_android_tree(root)
            process = FakeProcess()
            popen = Mock(return_value=process)
            calls = []

            def adb_call(args, _timeout):
                calls.append(list(args))
                if args == ["get-state"]:
                    return "device"
                if args == ["shell", "getprop", "sys.boot_completed"]:
                    return "1"
                if args == ["shell", "getprop", "ro.build.version.sdk"]:
                    return "36"
                return ""

            settings = EmulatorSettings(
                sdk, adb, emulator, DEFAULT_AVD_NAME, "emulator-5554", home,
                check_kvm=False, lock_path=root / "run" / "emulator.lock",
            )
            manager = EmulatorSupervisor(
                settings,
                popen=popen,
                adb_call=adb_call,
                process_finder=lambda _name: [],
                current_uid=lambda: 1001,
            )
            self.assertEqual(manager.start_device(), "started")
            popen.assert_called_once()
            command = popen.call_args.args[0]
            self.assertEqual(command[0], str(emulator))
            self.assertIn("-accel", command)
            self.assertIn("on", command)
            self.assertIn("-no-snapshot", command)
            self.assertIn(["-memory", "4096"], [command[index:index + 2] for index, value in enumerate(command) if value == "-memory"])
            self.assertIn(["-cores", "4"], [command[index:index + 2] for index, value in enumerate(command) if value == "-cores"])
            self.assertIn(["shell", "getprop", "sys.boot_completed"], calls)
            self.assertIn(["shell", "getprop", "ro.build.version.sdk"], calls)

    def test_emulator_start_timeout_stops_only_its_child_process(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sdk, adb, emulator, home, _avd_root = make_android_tree(root)
            process = FakeProcess()
            clock = FakeClock()
            settings = EmulatorSettings(
                sdk, adb, emulator, DEFAULT_AVD_NAME, "emulator-5554", home,
                boot_timeout=2, poll_interval=1, check_kvm=False, lock_path=root / "run" / "emulator.lock",
            )

            def unavailable(_args, _timeout):
                raise EmulatorServiceError("adb unavailable")

            manager = EmulatorSupervisor(
                settings,
                popen=lambda *_args, **_kwargs: process,
                adb_call=unavailable,
                process_finder=lambda _name: [],
                current_uid=lambda: 1001,
                clock=clock.now,
                sleep=clock.sleep,
            )
            with self.assertRaises(TimeoutError):
                manager.start_device()
            self.assertTrue(process.terminated)
            self.assertEqual(process.poll(), 0)

    def test_new_emulator_start_fails_and_stops_child_when_api_is_not_36(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sdk, adb, emulator, home, _avd_root = make_android_tree(root)
            process = FakeProcess()
            settings = EmulatorSettings(
                sdk, adb, emulator, DEFAULT_AVD_NAME, "emulator-5554", home,
                check_kvm=False, lock_path=root / "run" / "emulator.lock",
            )

            def wrong_api(args, _timeout):
                if args == ["get-state"]:
                    return "device"
                if args == ["shell", "getprop", "sys.boot_completed"]:
                    return "1"
                if args == ["shell", "getprop", "ro.build.version.sdk"]:
                    return "35"
                raise EmulatorServiceError("adb unavailable")

            manager = EmulatorSupervisor(
                settings,
                popen=lambda *_args, **_kwargs: process,
                adb_call=wrong_api,
                process_finder=lambda _name: [],
                current_uid=lambda: 1001,
            )
            with self.assertRaisesRegex(EmulatorServiceError, "expected API 36"):
                manager.start_device()
            self.assertTrue(process.terminated)

    def test_adopt_rejects_non_api36_without_killing_existing_emulator(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sdk, adb, emulator, home, _avd_root = make_android_tree(root)
            popen = Mock(side_effect=AssertionError("must not start a duplicate"))
            existing = EmulatorProcess(
                1234, 1001, (str(emulator), "-avd", DEFAULT_AVD_NAME), str(emulator.resolve())
            )
            settings = EmulatorSettings(
                sdk, adb, emulator, DEFAULT_AVD_NAME, "emulator-5554", home,
                check_kvm=False, lock_path=root / "run" / "emulator.lock",
            )

            def wrong_api(args, _timeout):
                if args == ["get-state"]:
                    return "device"
                if args == ["shell", "getprop", "sys.boot_completed"]:
                    return "1"
                if args == ["shell", "getprop", "ro.build.version.sdk"]:
                    return "35"
                return ""

            manager = EmulatorSupervisor(
                settings,
                popen=popen,
                adb_call=wrong_api,
                process_finder=lambda _name: [existing],
                current_uid=lambda: 1001,
            )
            with self.assertRaisesRegex(EmulatorServiceError, "expected API 36"):
                manager.start_device()
            popen.assert_not_called()
            self.assertEqual(manager.adopted_pid, existing.pid)

    def test_notify_readiness_reports_adopted_mode_after_api36_boot(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sdk, adb, emulator, home, _avd_root = make_android_tree(root)
            existing = EmulatorProcess(
                1234, 1001, (str(emulator), "-avd", DEFAULT_AVD_NAME), str(emulator.resolve())
            )
            notifications = []
            settings = EmulatorSettings(
                sdk, adb, emulator, DEFAULT_AVD_NAME, "emulator-5554", home,
                check_kvm=False, lock_path=root / "run" / "emulator.lock",
            )
            manager = EmulatorSupervisor(
                settings,
                adb_call=lambda args, _timeout: (
                    "device" if args == ["get-state"] else
                    "1" if args == ["shell", "getprop", "sys.boot_completed"] else
                    "36"
                ),
                process_finder=lambda _name: [existing],
                notifier=notifications.append,
                current_uid=lambda: 1001,
            )
            manager._monitor = lambda: setattr(manager, "stop_requested", True)
            manager._request_stop = lambda: None
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(manager.run(), 0)
            self.assertTrue(any(message.startswith("READY=1\n") for message in notifications))
            self.assertTrue(any("emulator_management_mode=ADOPTED" in message for message in notifications))
            self.assertIn("emulator_management_mode=ADOPTED", output.getvalue())

    def test_duplicate_avd_start_adopts_existing_process_instead_of_spawning(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sdk, adb, emulator, home, _avd_root = make_android_tree(root)
            popen = Mock(side_effect=AssertionError("duplicate emulator start"))
            existing = EmulatorProcess(1234, 1001, (str(emulator), "-avd", DEFAULT_AVD_NAME), str(emulator.resolve()))
            settings = EmulatorSettings(
                sdk, adb, emulator, DEFAULT_AVD_NAME, "emulator-5554", home,
                check_kvm=False, lock_path=root / "run" / "emulator.lock",
            )
            manager = EmulatorSupervisor(
                settings,
                popen=popen,
                adb_call=lambda args, _timeout: (
                    "device" if args == ["get-state"] else
                    "1" if args == ["shell", "getprop", "sys.boot_completed"] else
                    "36"
                ),
                process_finder=lambda _name: [existing],
                current_uid=lambda: 1001,
            )
            self.assertEqual(manager.start_device(), "adopted")
            popen.assert_not_called()

    def test_controlled_stop_targets_the_configured_emulator_only(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sdk, adb, emulator, home, _avd_root = make_android_tree(root)
            running = [EmulatorProcess(1234, 1001, (str(emulator), "-avd", DEFAULT_AVD_NAME), str(emulator.resolve()))]
            calls = []

            def stop_target(args, _timeout):
                calls.append(list(args))
                running.clear()
                return "OK"

            settings = EmulatorSettings(
                sdk, adb, emulator, DEFAULT_AVD_NAME, "emulator-5554", home,
                check_kvm=False, lock_path=root / "run" / "emulator.lock",
            )
            manager = EmulatorSupervisor(
                settings,
                adb_call=stop_target,
                process_finder=lambda _name: list(running),
                current_uid=lambda: 1001,
            )
            manager.adopted_pid = 1234
            manager._request_stop()
            self.assertEqual(calls, [["emu", "kill"]])

    def test_emulator_process_matching_handles_qemu_avd_arguments(self):
        self.assertTrue(process_matches_avd(("qemu-system-x86_64", "-avd", DEFAULT_AVD_NAME), DEFAULT_AVD_NAME))
        self.assertTrue(process_matches_avd(("qemu", f"-avd_name={DEFAULT_AVD_NAME}"), DEFAULT_AVD_NAME))
        self.assertFalse(process_matches_avd(("qemu", "-avd", "another-avd"), DEFAULT_AVD_NAME))

    def test_systemd_units_keep_runner_adb_and_emulator_lifecycles_distinct(self):
        root = Path(__file__).resolve().parents[1]
        runner = configparser.ConfigParser(interpolation=None, strict=False)
        adb = configparser.ConfigParser(interpolation=None, strict=False)
        emulator = configparser.ConfigParser(interpolation=None, strict=False)
        runner.read(root / "systemd" / "qa-runner.service", encoding="utf-8")
        adb.read(root / "systemd" / "qa-adb-server.service", encoding="utf-8")
        emulator.read(root / "systemd" / "qa-emulator.service", encoding="utf-8")
        self.assertEqual(runner["Service"]["User"], "qa-runner")
        self.assertEqual(adb["Service"]["User"], "cggmumu")
        self.assertEqual(emulator["Service"]["User"], "cggmumu")
        self.assertIn("EnvironmentFile=/etc/qa-runner-android.env", (root / "systemd" / "qa-runner.service").read_text(encoding="utf-8"))
        self.assertEqual(adb["Service"]["EnvironmentFile"], "/etc/qa-runner-android.env")
        self.assertEqual(emulator["Service"]["EnvironmentFile"], "/etc/qa-runner-android.env")
        self.assertEqual(emulator["Service"]["Type"], "notify")
        self.assertEqual(emulator["Service"]["Restart"], "on-failure")
        self.assertIn("Environment=PYTHONPATH=/opt/qa-runner/current", (root / "systemd" / "qa-emulator.service").read_text(encoding="utf-8"))
        self.assertIn("Environment=PYTHONPATH=/opt/qa-runner/current", (root / "systemd" / "qa-runner.service").read_text(encoding="utf-8"))
        self.assertIn("/var/log/qa-runner-android/emulator.log", (root / "systemd" / "qa-emulator.service").read_text(encoding="utf-8"))
        self.assertIn("/var/log/qa-runner-android/adb-server.log", (root / "systemd" / "qa-adb-server.service").read_text(encoding="utf-8"))
        self.assertIn("-L tcp:127.0.0.1:5037", (root / "scripts" / "run-adb-server.sh").read_text(encoding="utf-8"))
        self.assertNotIn("kill-server", (root / "scripts" / "run-adb-server.sh").read_text(encoding="utf-8"))
        self.assertNotIn("After=qa-emulator.service", (root / "systemd" / "qa-runner.service").read_text(encoding="utf-8"))

    def test_install_and_upgrade_wire_android_validation_and_managed_services(self):
        root = Path(__file__).resolve().parents[1]
        install = (root / "scripts" / "install-gcp-runner.sh").read_text(encoding="utf-8")
        upgrade = (root / "scripts" / "upgrade-gcp-runner.sh").read_text(encoding="utf-8")
        verify = (root / "scripts" / "verify-gcp-runner.sh").read_text(encoding="utf-8")
        diagnose = (root / "scripts" / "diagnose-gcp-runner.sh").read_text(encoding="utf-8")
        uninstall = (root / "scripts" / "uninstall-gcp-runner.sh").read_text(encoding="utf-8")
        for script in (install, upgrade):
            self.assertIn("validate-android-environment.py", script)
            self.assertIn("qa-adb-server.service", script)
            self.assertIn("qa-emulator.service", script)
            self.assertIn("merge-env-defaults.py", script)
            self.assertIn("align the existing configs explicitly", script)
            self.assertIn('--set "PATH=$ANDROID_PATH"', script)
            self.assertIn("pathlib.Path(path).parent", script)
        self.assertIn("--health-only", verify)
        self.assertIn("qa-emulator.service", verify)
        self.assertIn("qa-emulator.service", diagnose)
        self.assertIn("/var/lib/qa-runner", uninstall)
        self.assertIn("Android SDK, AVD", uninstall)
        self.assertNotIn("kill-server", install + upgrade + verify + diagnose + uninstall)


if __name__ == "__main__":
    unittest.main()
