from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
import zipfile
import configparser
from pathlib import Path
from unittest.mock import patch
import uuid

from qa_runner.adb import AdbClient
from qa_runner.app import RunnerApplication
from qa_runner.config import Settings
from qa_runner.errors import AdbCommandError, DeviceUnavailableError
from qa_runner.evidence import EvidenceStore
from qa_runner.locking import AdbExclusiveLock


class EmptyAdb:
    def devices(self):
        return []


class PhysicalAdb:
    def devices(self):
        return [{"serial": "usb:1-2", "state": "device", "attributes": {}}]


class ComponentTests(unittest.TestCase):
    def test_tailnet_binding_rejects_wildcards_and_wrong_port(self):
        base = Settings(token="x" * 64, bind_addr="0.0.0.0")
        with self.assertRaisesRegex(ValueError, "Tailscale IPv4"):
            base.validate_production()
        base = Settings(token="x" * 64, bind_addr="fd00::1")
        with self.assertRaisesRegex(ValueError, "Tailscale IPv4"):
            base.validate_production()
        base = Settings(token="x" * 64, port=443)
        with self.assertRaisesRegex(ValueError, "port 8443"):
            base.validate_production()

    def test_configured_serial_cannot_select_a_physical_device(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = Settings(
                token="x" * 64,
                device_serial="usb:1-2",
                evidence_dir=root / "evidence",
                upload_dir=root / "uploads",
                lock_file=root / "run" / "adb.lock",
            )
            app = RunnerApplication(settings, PhysicalAdb())
            with self.assertRaisesRegex(DeviceUnavailableError, "not connected"):
                app._select_target()

    def test_invalid_token_is_rejected(self):
        settings = Settings(token="short", cert_file=Path("missing.crt"), key_file=Path("missing.key"))
        with self.assertRaisesRegex(ValueError, "at least 40"):
            settings.validate_production()

    def test_adb_lock_is_shared_between_lock_instances(self):
        with tempfile.TemporaryDirectory() as directory:
            lock_path = Path(directory) / "adb.lock"
            first_lock = AdbExclusiveLock(lock_path)
            second_lock = AdbExclusiveLock(lock_path)
            first = first_lock.acquire()
            self.assertIsNotNone(first)
            self.assertIsNone(second_lock.acquire())
            first.release()
            second = second_lock.acquire()
            self.assertIsNotNone(second)
            second.release()

    def test_adb_child_does_not_inherit_bearer_token_or_use_shell(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            capture = root / "capture.json"
            executable = root / "fake-adb"
            executable.write_text(
                "#!/usr/bin/env python3\n"
                "import json, os, pathlib, sys\n"
                "pathlib.Path(os.environ['CAPTURE']).write_text(json.dumps({'args': sys.argv[1:], 'token': os.environ.get('QA_RUNNER_TOKEN')}))\n"
                "print('Success')\n",
                encoding="utf-8",
            )
            executable.chmod(0o755)
            apk = root / "app.apk"
            apk.write_bytes(b"apk")
            client = AdbClient(str(executable), root / "uploads", server_probe=lambda: None)
            with patch.dict(os.environ, {"QA_RUNNER_TOKEN": "s" * 64, "CAPTURE": str(capture)}):
                client.install("emulator-5554", apk)
            result = json.loads(capture.read_text(encoding="utf-8"))
            self.assertIsNone(result["token"])
            self.assertEqual(result["args"], ["-s", "emulator-5554", "install", "-r", "-t", str(apk)])

    def test_adb_uses_configured_nonstandard_absolute_path(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "android-sdk" / "platform-tools" / "adb"
            executable.parent.mkdir(parents=True)
            capture = root / "called-path"
            executable.write_text(
                "#!/usr/bin/env python3\nimport os, pathlib, sys\n"
                "pathlib.Path(os.environ['CAPTURE']).write_text(sys.argv[0])\nprint('ok')\n",
                encoding="utf-8",
            )
            executable.chmod(0o755)
            client = AdbClient(str(executable), root / "uploads", server_probe=lambda: None)
            with patch.dict(os.environ, {"CAPTURE": str(capture)}):
                self.assertEqual(client._run(["devices"]).strip(), b"ok")
            self.assertEqual(capture.read_text(encoding="utf-8"), str(executable))

    def test_adb_rejects_relative_executable_path(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "absolute"):
                AdbClient("adb", Path(directory) / "uploads")

    def test_adb_does_not_spawn_client_when_shared_server_is_unavailable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "fake-adb"
            capture = root / "should-not-exist"
            executable.write_text(
                "#!/usr/bin/env python3\nimport os, pathlib\n"
                "pathlib.Path(os.environ['CAPTURE']).write_text('called')\n",
                encoding="utf-8",
            )
            executable.chmod(0o755)

            def unavailable():
                raise AdbCommandError("ADB server is unavailable")

            client = AdbClient(str(executable), root / "uploads", server_probe=unavailable)
            with patch.dict(os.environ, {"CAPTURE": str(capture)}):
                with self.assertRaisesRegex(AdbCommandError, "unavailable"):
                    client.devices()
            self.assertFalse(capture.exists())

    def test_adb_rejects_android_failure_reported_with_zero_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "fake-adb"
            executable.write_text("#!/usr/bin/env python3\nprint('Error type 3')\n", encoding="utf-8")
            executable.chmod(0o755)
            client = AdbClient(str(executable), Path(directory) / "uploads", server_probe=lambda: None)
            with self.assertRaisesRegex(AdbCommandError, "did not confirm app launch"):
                client.start_app("emulator-5554", "com.example.app", ".MissingActivity")

    def test_evidence_archive_contains_only_allowlisted_files(self):
        with tempfile.TemporaryDirectory() as directory:
            store = EvidenceStore(Path(directory))
            evidence_id = store.create_bundle({"device.json": b"{}", "logcat.txt": b"ok"}, {"source": "test"})
            archive_path = store.export_zip(evidence_id)
            self.assertIsNotNone(archive_path)
            try:
                with zipfile.ZipFile(archive_path) as archive:
                    self.assertEqual(set(archive.namelist()), {"device.json", "logcat.txt", "manifest.json"})
                    self.assertTrue(all(".." not in name and "/" not in name for name in archive.namelist()))
            finally:
                archive_path.unlink(missing_ok=True)
            self.assertIsNone(store.export_zip("../../etc/passwd"))
            with self.assertRaises(ValueError):
                store.create_bundle({"../../outside": b"no"}, {})

    def test_expired_evidence_and_uploads_are_pruned(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            evidence_dir = root / "evidence"
            store = EvidenceStore(evidence_dir, retention_seconds=3600)
            evidence_id = store.create_bundle({"logcat.txt": b"old"}, {})
            old_time = time.time() - 8 * 24 * 3600
            os.utime(evidence_dir / evidence_id, (old_time, old_time))
            store.prune_expired()
            self.assertIsNone(store.export_zip(evidence_id))

            settings = Settings(
                token="x" * 64,
                evidence_dir=evidence_dir,
                upload_dir=root / "uploads",
                lock_file=root / "run" / "adb.lock",
                upload_retention_seconds=3600,
                evidence_retention_seconds=3600,
            )
            app = RunnerApplication(settings, EmptyAdb())
            old_upload = settings.upload_dir / f"{uuid.uuid4()}.apk"
            old_partial = settings.upload_dir / ".upload-stale.part"
            old_upload.write_bytes(b"old apk")
            old_partial.write_bytes(b"partial")
            os.utime(old_upload, (old_time, old_time))
            os.utime(old_partial, (old_time, old_time))
            app.prune_uploads()
            self.assertFalse(old_upload.exists())
            self.assertFalse(old_partial.exists())

    def test_adb_output_limit_stops_large_command_output(self):
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "fake-adb"
            executable.write_text("#!/usr/bin/env python3\nimport sys\nsys.stdout.buffer.write(b'x' * 4096)\n", encoding="utf-8")
            executable.chmod(0o755)
            client = AdbClient(str(executable), Path(directory) / "uploads", server_probe=lambda: None)
            with self.assertRaisesRegex(AdbCommandError, "output exceeded"):
                client._run(["test"], max_output_bytes=128)

    def test_bearer_token_does_not_appear_in_checked_in_deployment_template(self):
        root = Path(__file__).resolve().parents[1]
        unit = (root / "systemd" / "qa-runner.service").read_text(encoding="utf-8")
        self.assertIn("EnvironmentFile=/etc/qa-runner/runner.env", unit)
        self.assertIn("StandardOutput=journal", unit)
        self.assertIn("StandardError=journal", unit)
        self.assertNotIn("Authorization", unit)
        self.assertNotRegex(unit, r"QA_RUNNER_TOKEN=[A-Fa-f0-9]{40,}")

    def test_systemd_units_have_expected_sections_and_entrypoints(self):
        root = Path(__file__).resolve().parents[1]
        for name in (
            "qa-runner.service",
            "qa-adb-server.service",
            "qa-emulator.service",
            "qa-runner-cert-refresh.service",
            "qa-runner-cert-refresh.timer",
            "qa-runner-healthcheck.service",
            "qa-runner-healthcheck.timer",
        ):
            parser = configparser.ConfigParser(interpolation=None, strict=False)
            parser.read(root / "systemd" / name, encoding="utf-8")
            self.assertTrue(parser.sections(), name)
            if name.endswith(".service"):
                self.assertIn("Service", parser, name)
                self.assertIn("ExecStart", parser["Service"], name)
            else:
                self.assertIn("Timer", parser, name)
                self.assertIn("Unit", parser["Timer"], name)

    def test_adb_and_emulator_lifecycles_are_separate_from_runner(self):
        root = Path(__file__).resolve().parents[1]
        runner = (root / "systemd" / "qa-runner.service").read_text(encoding="utf-8")
        adb = (root / "systemd" / "qa-adb-server.service").read_text(encoding="utf-8")
        emulator = (root / "systemd" / "qa-emulator.service").read_text(encoding="utf-8")
        self.assertIn("User=qa-runner", runner)
        self.assertIn("User=cggmumu", adb)
        self.assertIn("User=cggmumu", emulator)
        self.assertNotIn("After=qa-emulator.service", runner)
        self.assertNotIn("PartOf=qa-runner.service", emulator)
        self.assertNotIn("ExecStop=", runner)
        self.assertNotIn("kill-server", runner)
        adb_server = (root / "scripts" / "run-adb-server.sh").read_text(encoding="utf-8")
        self.assertIn("tcp:127.0.0.1:5037", adb_server)
        self.assertIn("IPAddressDeny=any", adb)
        self.assertIn("IPAddressAllow=localhost", adb)
        self.assertNotIn("-a nodaemon server", adb)


if __name__ == "__main__":
    unittest.main()
