from __future__ import annotations

import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path

from qa_runner.app import RunnerApplication, make_handler
from qa_runner.config import Settings


PNG = b"\x89PNG\r\n\x1a\n" + b"fake-png-payload"
MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x00payload"


class FakeProcess:
    def poll(self):
        return None

    def wait(self, timeout=None):
        return 0


class FakeAdb:
    def __init__(self):
        self.calls = []
        self.online_devices = [
            {"serial": "emulator-5554", "state": "device", "attributes": {"model": "sdk_gphone64_x86_64"}}
        ]

    def devices(self):
        self.calls.append(("devices",))
        return list(self.online_devices)

    def get_property(self, serial, name):
        self.calls.append(("get_property", serial, name))
        values = {
            "ro.product.manufacturer": "Google",
            "ro.product.model": "Android SDK built for x86_64",
            "ro.build.version.release": "16",
            "ro.build.version.sdk": "36",
            "ro.product.name": "sdk_gphone64_x86_64",
            "ro.kernel.qemu": "1",
        }
        return values[name]

    def logcat(self, serial, lines):
        self.calls.append(("logcat", serial, lines))
        return b"--------- beginning of main\nI/Test: hello\n"

    def screenshot(self, serial):
        self.calls.append(("screenshot", serial))
        return PNG

    def install(self, serial, apk_path):
        self.calls.append(("install", serial, str(apk_path)))

    def start_app(self, serial, package, activity):
        self.calls.append(("start_app", serial, package, activity))

    def stop_app(self, serial, package):
        self.calls.append(("stop_app", serial, package))

    def start_recording(self, serial, remote_path):
        self.calls.append(("start_recording", serial, remote_path))
        return FakeProcess()

    def stop_recording(self, serial, remote_path, process):
        self.calls.append(("stop_recording", serial, remote_path))
        return MP4


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        root = Path(cls.temp_dir.name)
        cls.settings = Settings(
            token="t" * 64,
            bind_addr="100.67.72.66",
            port=8443,
            evidence_dir=root / "evidence",
            upload_dir=root / "uploads",
            lock_file=root / "run" / "adb.lock",
            log_file=root / "log" / "runner.log",
            max_apk_bytes=1024,
        )
        cls.fake_adb = FakeAdb()
        cls.app = RunnerApplication(cls.settings, cls.fake_adb)
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(cls.app))
        cls.server.daemon_threads = True
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)
        cls.temp_dir.cleanup()

    def request(self, method, path, body=None, content_type=None, token="t" * 64):
        headers = {}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        if content_type:
            headers["Content-Type"] = content_type
        request = urllib.request.Request(self.base_url + path, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=4) as response:
                return response.status, response.headers, response.read()
        except urllib.error.HTTPError as response:
            return response.code, response.headers, response.read()

    @staticmethod
    def json_body(value):
        return json.dumps(value).encode("utf-8")

    @staticmethod
    def make_apk(payload=b"small-test-apk"):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_STORED) as archive:
            archive.writestr("AndroidManifest.xml", payload)
        return stream.getvalue()

    def test_health_is_public_minimal_and_no_store(self):
        status, headers, body = self.request("GET", "/health", token=None)
        self.assertEqual(status, 200)
        self.assertEqual(headers.get_content_type(), "application/json")
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        payload = json.loads(body)
        self.assertEqual(payload["status"], "ok")
        self.assertNotIn("token", body.decode().lower())

    def test_api_requires_bearer_token(self):
        start = len(self.fake_adb.calls)
        for token in (None, "wrong-token"):
            status, _, body = self.request("GET", "/api/v1/device", token=token)
            self.assertEqual(status, 401)
            self.assertNotIn("t" * 64, body.decode())
        self.assertEqual(len(self.fake_adb.calls), start)

    def test_device_and_emulator_discovery(self):
        status, _, body = self.request("GET", "/api/v1/device")
        payload = json.loads(body)
        self.assertEqual(status, 200)
        self.assertTrue(payload["connected"])
        self.assertEqual(payload["target_serial"], "emulator-5554")

        status, _, body = self.request("GET", "/api/v1/emulator")
        emulator = json.loads(body)
        self.assertEqual(status, 200)
        self.assertEqual(emulator["api_level"], "36")
        self.assertTrue(emulator["is_emulator"])
        self.assertEqual(emulator["configured_name"], "AIOrb_API36_Pixel2")

    def test_ambiguous_emulator_is_not_selected(self):
        self.fake_adb.online_devices.append({"serial": "emulator-5556", "state": "device", "attributes": {}})
        status, _, body = self.request("GET", "/api/v1/device")
        payload = json.loads(body)
        self.assertEqual(status, 200)
        self.assertFalse(payload["connected"])
        self.assertEqual(payload["selection_error"], "ambiguous_emulators")
        status, _, body = self.request("GET", "/api/v1/emulator")
        self.assertEqual(status, 409)
        self.assertEqual(json.loads(body)["error"]["code"], "ambiguous_emulators")
        self.fake_adb.online_devices.pop()

    def test_apk_upload_install_and_size_limit(self):
        apk = self.make_apk()
        status, _, body = self.request("POST", "/api/v1/apk", apk, "application/vnd.android.package-archive")
        self.assertEqual(status, 201)
        upload_id = json.loads(body)["upload_id"]
        status, _, body = self.request("POST", f"/api/v1/apk/{upload_id}/install")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["status"], "installed")
        self.assertTrue(any(call[0] == "install" for call in self.fake_adb.calls))

        status, _, body = self.request("POST", "/api/v1/apk", self.make_apk(b"x" * 2048), "application/octet-stream")
        self.assertEqual(status, 413)
        self.assertEqual(json.loads(body)["error"]["code"], "payload_too_large")

    def test_invalid_apk_and_media_type_are_rejected(self):
        status, _, body = self.request("POST", "/api/v1/apk", b"not an apk", "application/octet-stream")
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body)["error"]["code"], "invalid_apk")
        status, _, body = self.request("POST", "/api/v1/apk", self.make_apk(), "text/plain")
        self.assertEqual(status, 415)

    def test_app_package_validation_and_controls(self):
        start = len(self.fake_adb.calls)
        status, _, body = self.request("POST", "/api/v1/app/start", self.json_body({"package": "com.good.app;id"}), "application/json")
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body)["error"]["code"], "invalid_package")
        self.assertEqual(len(self.fake_adb.calls), start)

        status, _, body = self.request("POST", "/api/v1/app/start", self.json_body({"package": "com.example.app", "activity": ".MainActivity"}), "application/json")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["status"], "started")
        self.assertIn(("start_app", "emulator-5554", "com.example.app", ".MainActivity"), self.fake_adb.calls)

        status, _, body = self.request("POST", "/api/v1/app/start", self.json_body({"package": "com.example.app", "activity": "com.example.app.HomeActivity"}), "application/json")
        self.assertEqual(status, 200)
        self.assertIn(("start_app", "emulator-5554", "com.example.app", "com.example.app.HomeActivity"), self.fake_adb.calls)

        status, _, body = self.request("POST", "/api/v1/app/start", self.json_body({"package": "com.example.app", "activity": "com.other.HomeActivity"}), "application/json")
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body)["error"]["code"], "invalid_activity")

        status, _, body = self.request("POST", "/api/v1/app/stop", self.json_body({"package": "com.example.app"}), "application/json")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["status"], "stopped")

    def test_logcat_bounds_and_response(self):
        status, headers, body = self.request("GET", "/api/v1/logcat?lines=20")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get_content_type(), "text/plain")
        self.assertIn(b"I/Test: hello", body)
        self.assertIn(("logcat", "emulator-5554", 20), self.fake_adb.calls)
        status, _, body = self.request("GET", "/api/v1/logcat?lines=5001")
        self.assertEqual(status, 400)

    def test_screenshot_and_evidence_zip(self):
        status, headers, body = self.request("GET", "/api/v1/screenshot")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get_content_type(), "image/png")
        self.assertEqual(body, PNG)
        evidence_id = headers.get("X-Evidence-ID")
        self.assertIsNotNone(evidence_id)

        status, headers, body = self.request("GET", f"/api/v1/evidence/{evidence_id}.zip")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get_content_type(), "application/zip")
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            self.assertEqual(set(archive.namelist()), {"device.json", "manifest.json", "screenshot.png"})
            manifest = json.loads(archive.read("manifest.json"))
            self.assertEqual(manifest["evidence_id"], evidence_id)

    def test_evidence_export_options(self):
        status, _, body = self.request("POST", "/api/v1/evidence", self.json_body({"include_screenshot": False, "include_logcat": True, "logcat_lines": 3}), "application/json")
        self.assertEqual(status, 201)
        evidence_id = json.loads(body)["evidence_id"]
        status, _, zip_body = self.request("GET", f"/api/v1/evidence/{evidence_id}.zip")
        with zipfile.ZipFile(io.BytesIO(zip_body)) as archive:
            self.assertEqual(set(archive.namelist()), {"device.json", "logcat.txt", "manifest.json"})
        self.assertIn(("logcat", "emulator-5554", 3), self.fake_adb.calls)

    def test_recording_retains_exclusive_lock_until_stop(self):
        status, _, body = self.request("POST", "/api/v1/recording/start")
        self.assertEqual(status, 202)
        recording_id = json.loads(body)["recording_id"]

        status, _, body = self.request("GET", f"/api/v1/recording/{recording_id}")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["status"], "recording")

        status, _, body = self.request("GET", "/api/v1/device")
        self.assertEqual(status, 423)
        self.assertEqual(json.loads(body)["error"]["code"], "adb_busy")

        status, _, body = self.request("POST", "/api/v1/apk", self.make_apk(), "application/octet-stream")
        self.assertEqual(status, 423)
        self.assertEqual(json.loads(body)["error"]["code"], "recording_active")

        status, _, body = self.request("POST", f"/api/v1/recording/{recording_id}/stop")
        self.assertEqual(status, 200)
        evidence_id = json.loads(body)["evidence_id"]
        status, _, body = self.request("POST", f"/api/v1/recording/{recording_id}/stop")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["evidence_id"], evidence_id)
        status, _, zip_body = self.request("GET", f"/api/v1/evidence/{evidence_id}.zip")
        with zipfile.ZipFile(io.BytesIO(zip_body)) as archive:
            self.assertEqual(set(archive.namelist()), {"device.json", "logcat.txt", "manifest.json", "recording.mp4"})
            self.assertEqual(archive.read("recording.mp4"), MP4)

    def test_recording_timeout_releases_lock_and_saves_evidence(self):
        recording_id, _ = self.app.start_recording()
        self.app._expire_recording(recording_id)
        lease = self.app.adb_lock.acquire()
        self.assertIsNotNone(lease)
        lease.release()
        self.assertIsNone(self.app._active_recording)
        status, _, body = self.request("GET", f"/api/v1/recording/{recording_id}")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["status"], "stopped")

    def test_unknown_routes_and_evidence_ids_do_not_escape_storage(self):
        status, _, _ = self.request("GET", "/api/v1/nope")
        self.assertEqual(status, 404)
        status, _, body = self.request("GET", "/api/v1/evidence/../../etc/passwd.zip")
        self.assertEqual(status, 404)
        self.assertEqual(json.loads(body)["error"]["code"], "not_found")


if __name__ == "__main__":
    unittest.main()
