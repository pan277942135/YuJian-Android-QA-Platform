from __future__ import annotations

import io
import json
import tarfile
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path

from qa_runner.app import RunnerApplication, make_handler
from qa_runner.androidtest_jobs import FixedAndroidTestJobs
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
        self.api_level = "36"
        self.invalid_mask_trace = False
        self.instrumentation_result = {
            "output": b"INSTRUMENTATION_STATUS: stream=\n.\nINSTRUMENTATION_RESULT: stream=\nOK (1 test)\nINSTRUMENTATION_CODE: 0\n",
            "return_code": 0,
            "timed_out": False,
        }

    def devices(self):
        self.calls.append(("devices",))
        return list(self.online_devices)

    def get_property(self, serial, name):
        self.calls.append(("get_property", serial, name))
        values = {
            "ro.product.manufacturer": "Google",
            "ro.product.model": "Android SDK built for x86_64",
            "ro.build.version.release": "16",
            "ro.build.version.sdk": self.api_level,
            "ro.product.name": "sdk_gphone64_x86_64",
            "ro.kernel.qemu": "1",
        }
        return values[name]

    def logcat(self, serial, lines):
        self.calls.append(("logcat", serial, lines))
        return (
            b"--------- beginning of main\nI/Test: hello\nI/Recognition: DETECTOR_START attempt=attempt-fixed-1 uptime_ms=1000\n"
            b"I/Recognition: DETECTOR_END attempt=attempt-fixed-1 uptime_ms=1200 duration_ms=200\n"
            b"I/Recognition: CLASSIFIER_START attempt=attempt-fixed-1 uptime_ms=1300\n"
            b"I/Recognition: SLIMSAM_START attempt=attempt-fixed-1 uptime_ms=1320\n"
            b"I/Recognition: CLASSIFIER_END attempt=attempt-fixed-1 uptime_ms=1800 duration_ms=500\n"
            b"I/Recognition: SLIMSAM_END attempt=attempt-fixed-1 uptime_ms=1900 duration_ms=580\n"
            b"I/Recognition: MASK_IDENTITY_CHECK attempt=attempt-fixed-1 actualMaskSha="
            + b"a" * 64 + b"\nI/Recognition: event_dispatched name=CONTOUR_RENDER_RECEIPT attempt=attempt-fixed-1\n"
        )

    def screenshot(self, serial):
        self.calls.append(("screenshot", serial))
        return PNG

    def install(self, serial, apk_path):
        self.calls.append(("install", serial, str(apk_path)))

    def package_path(self, serial, package):
        self.calls.append(("package_path", serial, package))
        return f"package:/data/app/{package}/base.apk"

    def run_fixed_recognition_handoff_test(self, serial, timeout):
        self.calls.append(("fixed_androidtest", serial, timeout))
        return dict(self.instrumentation_result)

    def pull_fixed_recognition_evidence(self, serial):
        self.calls.append(("pull_fixed_evidence", serial))
        tar_bytes = io.BytesIO()
        events = (
            b'{"sequence":1,"event":"PHOTO_SELECTION_TAPPED","status":"STARTED","elapsedRealtimeNs":100,"attemptId":"attempt-fixed-1"}\n'
            b'{"sequence":2,"event":"RESULT_PAGE_RESUMED_AND_VISIBLE","status":"PASS","elapsedRealtimeNs":10000000000,"attemptId":"attempt-fixed-1"}\n'
            b'{"sequence":3,"event":"RESULT_RENDERED","status":"PASS","elapsedRealtimeNs":11000000000,"attemptId":"attempt-fixed-1"}\n'
        )
        attempt = "attempt-fixed-1"
        session = "session-fixed-1"
        stage_ids = [
            "PHOTO_STABLE", "ORB_WAKE", "ORB_RELEASE", "PERIMETER_ARRIVAL", "PATH_TO_FISH",
            "CONTOUR_A", "CONTOUR_B", "CONTOUR_C", "FISH_GOLD_PEAK", "ORB_RETURN",
            "ORB_TO_NAME", "SPECIES_NAME_REVEAL", "RESIDUE_SETTLE",
        ]
        required_ms = [0, 350, 600, 125, 125, 450, 450, 450, 1000, 350, 850, 800, 450]
        cursor = 1000
        stages = []
        for stage_id, duration in zip(stage_ids, required_ms):
            stages.append({
                "stageId": stage_id, "attemptId": attempt,
                "stageStartTimestampMs": cursor, "stageEndTimestampMs": cursor + duration,
                "stageDurationMs": duration, "requiredDurationMs": duration,
            })
            cursor += duration
        identity = {"recognitionSessionId": session, "recognitionAttemptId": attempt}
        runtime_matrix = {
            "identity": identity, "firstFrameCommittedTimestampMs": 1000, "stageCount": 13,
            "stageSequencePass": True, "stageDurationContractPass": True,
            "requiredAnimationBudgetMs": 6000,
        }
        result_handoff = {
            "identity": identity,
            "events": [{
                "attemptId": attempt, "substage": stage, "timestamp": 9000 + index,
                "glyphSpeciesName": "黄骨鱼", "glyphNameStable": True,
                "glyphRevealRendered": True, "accepted": True,
            } for index, stage in enumerate((
                "NAME_STABLE", "PHOTO_SETTLE", "RESULT_SCENE_HANDOFF",
                "RESULT_INFO_ARRIVAL", "RESULT_SCENE_STABLE",
            ))],
        }
        files = {
            "runtime_trace/events.jsonl": events,
            "production_e2e_test_report.json": json.dumps({
                "status": "PASS", "recognitionSessionId": session,
                "recognitionAttemptId": attempt, "resultScreenshotSha256": "b" * 64,
            }).encode(),
            "handoff/app_runtime_evidence/runtime_matrix.json": json.dumps(runtime_matrix).encode(),
            "handoff/app_runtime_evidence/stage_timeline.json": json.dumps({"identity": identity, "stages": stages}).encode(),
            "handoff/app_runtime_evidence/path_identity_trace.json": json.dumps({
                "identity": identity, "fullReveal": True, "fishPathId": "fish-path-1",
                "returnPathId": "fish-path-1", "maskSha256": ("c" if self.invalid_mask_trace else "a") * 64, "status": "PASS",
            }).encode(),
            "handoff/app_runtime_evidence/result_handoff_trace.json": json.dumps(result_handoff).encode(),
            "handoff/app_runtime_evidence/result_navigation_trace.json": json.dumps({"status": "PASS", "identity": identity}).encode(),
            "handoff/app_runtime_evidence/result_stability_report.json": json.dumps({"status": "PASS"}).encode(),
            "handoff/app_runtime_evidence/qualification_report.json": json.dumps({
                "checks": [{"id": name, "status": "PASS"} for name in (
                    "T04_DETECTOR", "T05_CLASSIFIER", "T06_SLIMSAM", "T07_MASK_GEOMETRY",
                    "T08_PATH_LEDGER", "T09_RETURN", "T14_STAGE_SEQUENCE", "T15_STAGE_DURATION",
                    "T16_PRODUCTION_NAVIGATION", "T17_HANDOFF_IDENTITY", "T18_NAME_STABLE",
                    "T19_PHOTO_SETTLE", "T20_RESULT_SCENE_HANDOFF", "T21_RESULT_INFO_ARRIVAL",
                    "T22_RESULT_SCENE_STABLE", "T23_EVENT_ORDERING", "T24_EVENT_IDEMPOTENCY",
                    "T25_RESULT_STABLE", "T26_PLAYBACK", "T27_APK_PROVENANCE",
                )]
            }).encode(),
        }
        with tarfile.open(fileobj=tar_bytes, mode="w") as archive:
            for name, content in files.items():
                info = tarfile.TarInfo("./" + name)
                info.size = len(content)
                archive.addfile(info, io.BytesIO(content))
        return tar_bytes.getvalue()

    def capture_last_anr(self, serial):
        self.calls.append(("last_anr", serial))
        return b"No ANR has occurred.\n"

    def capture_app_thread_stacks(self, serial):
        self.calls.append(("thread_stacks", serial))
        return b"test stack\n"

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

    def test_fixed_recognition_androidtest_job_is_idempotent_and_returns_bound_evidence(self):
        app_upload = self.upload_apk(self.make_apk())
        test_upload = self.upload_apk(self.make_apk(b"androidtest"))
        job_id = "b3a5ac1a-3153-4ab2-93d4-e08bd1e358c4"
        payload = {
            "job_id": job_id,
            "source_sha": "a" * 40,
            "ci_run_id": "47026650336",
            "artifact_id": "15682369566",
            "app_upload_id": app_upload["upload_id"],
            "app_sha256": app_upload["sha256"],
            "test_upload_id": test_upload["upload_id"],
            "test_sha256": test_upload["sha256"],
        }
        start = len(self.fake_adb.calls)
        status, _, body = self.request("POST", "/api/v1/recognition-result-handoff/jobs", self.json_body(payload), "application/json")
        self.assertEqual(status, 202)
        accepted = json.loads(body)
        self.assertEqual(accepted["job_id"], job_id)
        self.assertEqual(accepted["request"]["test_method"], "hostedApi36HomePickerAutoRecognitionCompletesResultHandoff")
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            status, _, body = self.request("GET", f"/api/v1/recognition-result-handoff/jobs/{job_id}")
            state = json.loads(body)
            if state["status"] in {"completed", "failed"}:
                break
            time.sleep(0.01)
        self.assertEqual(status, 200)
        self.assertEqual(state["status"], "completed", state)
        self.assertEqual(state["result"]["status"], "PASS")
        self.assertEqual(state["result"]["attempt_id"], "attempt-fixed-1")
        self.assertEqual(state["result"]["last_successful_node"], "RESULT_RENDERED")
        self.assertEqual(state["result"]["production_trace"]["attempt_id"], "attempt-fixed-1")
        self.assertEqual(state["result"]["production_trace"]["validation_errors"], [])
        self.assertEqual(state["result"]["production_trace"]["classifier_slim_sam_parallel_overlap_ms"], 480)
        self.assertEqual(len(state["result"]["production_trace"]["scene_stage_timestamps"]), 13)
        self.assertEqual(state["result"]["app_sha256"], app_upload["sha256"])
        self.assertEqual(state["result"]["test_sha256"], test_upload["sha256"])
        self.assertEqual(sum(call[0] == "fixed_androidtest" for call in self.fake_adb.calls[start:]), 1)

        repeated_status, _, repeated_body = self.request(
            "POST", "/api/v1/recognition-result-handoff/jobs", self.json_body(payload), "application/json"
        )
        self.assertEqual(repeated_status, 200)
        repeated = json.loads(repeated_body)
        self.assertTrue(repeated["reused"])
        self.assertEqual(repeated["job_id"], job_id)
        self.assertEqual(sum(call[0] == "fixed_androidtest" for call in self.fake_adb.calls[start:]), 1)

        zip_status, _, zip_body = self.request("GET", state["evidence_url"])
        self.assertEqual(zip_status, 200)
        with zipfile.ZipFile(io.BytesIO(zip_body)) as archive:
            self.assertIsNone(archive.testzip())
            manifest = json.loads(archive.read("manifest.json"))
            job_result = json.loads(archive.read("job-result.json"))
            self.assertEqual(manifest["metadata"]["job_id"], job_id)
            self.assertEqual(manifest["metadata"]["app_sha256"], app_upload["sha256"])
            self.assertEqual(job_result["attempt_id"], "attempt-fixed-1")
            self.assertIn("app-evidence.zip", archive.namelist())

    def test_fixed_recognition_production_parser_rejects_unbound_mask_hash(self):
        self.fake_adb.invalid_mask_trace = True
        try:
            raw_tar = self.fake_adb.pull_fixed_recognition_evidence("emulator-5554")
            app_zip, _ = FixedAndroidTestJobs._safe_app_evidence_zip(raw_tar)
            parsed = FixedAndroidTestJobs._read_attempt_trace(app_zip, self.fake_adb.logcat("emulator-5554", 5000))
            errors = parsed["production_trace"]["validation_errors"]
            self.assertIn("MASK_ARTIFACT_HASH_NOT_BOUND_TO_PRODUCTION_RESULT", errors)
        finally:
            self.fake_adb.invalid_mask_trace = False

    def test_fixed_recognition_androidtest_rejects_any_test_override(self):
        payload = {
            "job_id": "a82e60bf-2b4c-4d5f-a241-7a1947cab272",
            "source_sha": "b" * 40,
            "ci_run_id": "47026650336",
            "artifact_id": "15682369566",
            "app_upload_id": "87f3219b-c5d9-44e6-a04f-7b5ac7955b28",
            "app_sha256": "0" * 64,
            "test_upload_id": "9cc14ed6-6547-402c-a39d-f4da3725dc33",
            "test_sha256": "1" * 64,
            "test_method": "arbitrary.Test#anything",
        }
        status, _, body = self.request(
            "POST", "/api/v1/recognition-result-handoff/jobs", self.json_body(payload), "application/json"
        )
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body)["error"]["code"], "invalid_request")

    def test_fixed_recognition_androidtest_timeout_collects_diagnostics_and_releases_lock(self):
        prior = dict(self.fake_adb.instrumentation_result)
        self.fake_adb.instrumentation_result = {"output": b"INSTRUMENTATION_STATUS: stream=waiting\n", "return_code": None, "timed_out": True}
        try:
            app_upload = self.upload_apk(self.make_apk(b"timeout-app"))
            test_upload = self.upload_apk(self.make_apk(b"timeout-test"))
            job_id = "d76fab2d-6932-4a8d-ae83-48bf26bd2369"
            payload = {
                "job_id": job_id,
                "source_sha": "c" * 40,
                "ci_run_id": "47026650336",
                "artifact_id": "15682369566",
                "app_upload_id": app_upload["upload_id"],
                "app_sha256": app_upload["sha256"],
                "test_upload_id": test_upload["upload_id"],
                "test_sha256": test_upload["sha256"],
            }
            status, _, body = self.request("POST", "/api/v1/recognition-result-handoff/jobs", self.json_body(payload), "application/json")
            self.assertEqual(status, 202)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                status, _, body = self.request("GET", f"/api/v1/recognition-result-handoff/jobs/{job_id}")
                state = json.loads(body)
                if state["status"] in {"completed", "failed"}:
                    break
                time.sleep(0.01)
            self.assertEqual(state["status"], "failed")
            self.assertEqual(state["result"]["failure_code"], "ANDROIDTEST_TIMEOUT")
            self.assertTrue(state["result"]["timed_out"])
            self.assertIn(("last_anr", "emulator-5554"), self.fake_adb.calls)
            self.assertIn(("thread_stacks", "emulator-5554"), self.fake_adb.calls)
            self.assertTrue(any(call[0] == "stop_app" for call in self.fake_adb.calls))
            lease = self.app.adb_lock.acquire()
            self.assertIsNotNone(lease)
            lease.release()
            status, _, archive_bytes = self.request("GET", state["evidence_url"])
            self.assertEqual(status, 200)
            with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
                self.assertIn("last_anr.txt", archive.namelist())
                self.assertIn("thread_stacks.txt", archive.namelist())
        finally:
            self.fake_adb.instrumentation_result = prior

    def test_fixed_recognition_job_requires_one_api36_emulator(self):
        app_upload = self.upload_apk(self.make_apk(b"device-app"))
        test_upload = self.upload_apk(self.make_apk(b"device-test"))
        self.fake_adb.api_level = "35"
        job_id = "e1142b22-27ef-4f66-8bc0-4ff785b1e507"
        payload = {
            "job_id": job_id,
            "source_sha": "d" * 40,
            "ci_run_id": "47026650336",
            "artifact_id": "15682369566",
            "app_upload_id": app_upload["upload_id"],
            "app_sha256": app_upload["sha256"],
            "test_upload_id": test_upload["upload_id"],
            "test_sha256": test_upload["sha256"],
        }
        start = len(self.fake_adb.calls)
        try:
            status, _, body = self.request("POST", "/api/v1/recognition-result-handoff/jobs", self.json_body(payload), "application/json")
            self.assertEqual(status, 202)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                status, _, body = self.request("GET", f"/api/v1/recognition-result-handoff/jobs/{job_id}")
                state = json.loads(body)
                if state["status"] in {"completed", "failed"}:
                    break
                time.sleep(0.01)
            self.assertEqual(state["status"], "failed")
            self.assertEqual(state["result"]["failure_code"], "DEVICE_NOT_API36_EMULATOR")
            self.assertFalse(any(call[0] == "fixed_androidtest" for call in self.fake_adb.calls[start:]))
            self.assertTrue(any(call[0] == "screenshot" for call in self.fake_adb.calls[start:]))
            self.assertTrue(any(call[0] == "logcat" for call in self.fake_adb.calls[start:]))
        finally:
            self.fake_adb.api_level = "36"

    def test_unknown_routes_and_evidence_ids_do_not_escape_storage(self):
        status, _, _ = self.request("GET", "/api/v1/nope")
        self.assertEqual(status, 404)
        status, _, body = self.request("GET", "/api/v1/evidence/../../etc/passwd.zip")
        self.assertEqual(status, 404)
        self.assertEqual(json.loads(body)["error"]["code"], "not_found")

    def upload_apk(self, apk):
        status, _, body = self.request("POST", "/api/v1/apk", apk, "application/vnd.android.package-archive")
        self.assertEqual(status, 201)
        return json.loads(body)


if __name__ == "__main__":
    unittest.main()
