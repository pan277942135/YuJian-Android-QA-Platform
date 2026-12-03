"""HTTP API and orchestration for the single-emulator QA Runner."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import shutil
import tempfile
import time
import threading
import uuid
import zipfile
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Iterator
from urllib.parse import parse_qs, urlsplit

from . import __version__
from .adb import AdbClient
from .androidtest_jobs import FixedAndroidTestJobs
from .config import Settings
from .errors import (
    AdbBusyError,
    AdbCommandError,
    AdbTimeoutError,
    AmbiguousDeviceError,
    ApiError,
    DeviceUnavailableError,
    StorageLimitError,
)
from .evidence import EvidenceStore
from .locking import AdbExclusiveLock, AdbLease

logger = logging.getLogger("qa_runner")
PACKAGE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+$")
ACTIVITY_RE = re.compile(r"^(?:\.[A-Za-z0-9_$]+|[A-Za-z_][A-Za-z0-9_$]*(?:\.[A-Za-z0-9_$]+)*)$")
UUID_RE = re.compile(r"^[0-9a-fA-F-]{36}$")
MAX_JSON_BYTES = 64 * 1024
MAX_LOGCAT_LINES = 5_000
MAX_LOGCAT_BYTES = 5 * 1024 * 1024
MIN_RECORDING_FREE_BYTES = 320 * 1024 * 1024
APK_FREE_SPACE_RESERVE = 320 * 1024 * 1024


class RunnerApplication:
    def __init__(self, settings: Settings, adb: AdbClient | None = None):
        self.settings = settings
        self.settings.upload_dir.mkdir(parents=True, exist_ok=True, mode=0o750)
        self.settings.evidence_dir.mkdir(parents=True, exist_ok=True, mode=0o750)
        self.adb = adb or AdbClient(settings.adb_path, settings.upload_dir)
        self.adb_lock = AdbExclusiveLock(settings.lock_file)
        self.evidence = EvidenceStore(settings.evidence_dir, settings.evidence_retention_seconds)
        self.androidtest_jobs = FixedAndroidTestJobs(
            settings.upload_dir,
            self.adb,
            self.adb_lock,
            self.evidence,
            self._select_unique_api36_emulator,
            self._emulator_details,
        )
        self._recording_state_lock = threading.Lock()
        self._storage_lock = threading.Lock()
        self._active_recording: dict | None = None
        self._completed_recordings: dict[str, str] = {}

    def prune_uploads(self) -> None:
        now = time.time()
        upload_cutoff = now - self.settings.upload_retention_seconds
        partial_cutoff = upload_cutoff
        for item in self.settings.upload_dir.iterdir():
            try:
                age = item.stat(follow_symlinks=False).st_mtime
            except FileNotFoundError:
                continue
            if item.is_symlink() or not item.is_file():
                continue
            if age < upload_cutoff and item.suffix == ".apk" and _valid_uuid(item.stem):
                item.unlink(missing_ok=True)
            elif age < partial_cutoff and item.name.startswith(".upload-") and item.suffix == ".part":
                item.unlink(missing_ok=True)

    @contextmanager
    def _adb_lease(self, existing: AdbLease | None = None) -> Iterator[AdbLease]:
        if existing is not None:
            yield existing
            return
        lease = self.adb_lock.acquire()
        if lease is None:
            raise AdbBusyError("The emulator is in use by another request")
        try:
            yield lease
        finally:
            lease.release()

    def _connected_devices(self) -> list[dict]:
        return self.adb.devices()

    def _select_target(self, devices: list[dict] | None = None) -> str:
        devices = devices if devices is not None else self._connected_devices()
        ready = [item for item in devices if item.get("state") == "device"]
        if self.settings.device_serial:
            for device in ready:
                if device["serial"] == self.settings.device_serial and device["serial"].startswith("emulator-"):
                    return device["serial"]
            raise DeviceUnavailableError("Configured emulator is not connected")
        emulators = [item for item in ready if item.get("serial", "").startswith("emulator-")]
        if not emulators:
            raise DeviceUnavailableError("No online Android emulator is connected")
        if len(emulators) > 1:
            raise AmbiguousDeviceError("More than one online emulator is connected; configure QA_RUNNER_DEVICE_SERIAL")
        return emulators[0]["serial"]

    def _select_unique_api36_emulator(self) -> str:
        devices = self._connected_devices()
        emulators = [item for item in devices if item.get("state") == "device" and item.get("serial", "").startswith("emulator-")]
        if not emulators:
            raise DeviceUnavailableError("No online Android emulator is connected")
        if len(emulators) != 1:
            raise AmbiguousDeviceError("The fixed AndroidTest requires exactly one online emulator")
        serial = emulators[0]["serial"]
        if self.settings.device_serial and serial != self.settings.device_serial:
            raise DeviceUnavailableError("The unique online emulator does not match the configured API 36 device")
        return serial

    def _emulator_details(self, serial: str) -> dict:
        props = {
            "manufacturer": self.adb.get_property(serial, "ro.product.manufacturer"),
            "model": self.adb.get_property(serial, "ro.product.model"),
            "android_version": self.adb.get_property(serial, "ro.build.version.release"),
            "api_level": self.adb.get_property(serial, "ro.build.version.sdk"),
            "product": self.adb.get_property(serial, "ro.product.name"),
            "is_emulator": self.adb.get_property(serial, "ro.kernel.qemu") == "1",
        }
        return {
            "serial": serial,
            "configured_name": self.settings.emulator_name,
            **props,
        }

    def device_payload(self) -> dict:
        with self._adb_lease():
            devices = self._connected_devices()
            target = None
            selection_error = None
            try:
                target = self._select_target(devices)
            except DeviceUnavailableError:
                pass
            except AmbiguousDeviceError:
                selection_error = "ambiguous_emulators"
            return {
                "devices": devices,
                "target_serial": target,
                "connected": target is not None,
                "selection_error": selection_error,
            }

    def emulator_payload(self) -> dict:
        with self._adb_lease():
            serial = self._select_target()
            return self._emulator_details(serial)

    def capture_screenshot(self) -> tuple[bytes, str]:
        with self._adb_lease():
            serial = self._select_target()
            image = self.adb.screenshot(serial)
            details = self._emulator_details(serial)
            with self._storage_lock:
                evidence_id = self.evidence.create_bundle(
                    {"screenshot.png": image, "device.json": _json_bytes(details)},
                    {"source": "screenshot", "serial": serial},
                )
            return image, evidence_id

    def create_evidence(self, include_screenshot: bool, include_logcat: bool, logcat_lines: int) -> str:
        with self._adb_lease():
            serial = self._select_target()
            details = self._emulator_details(serial)
            artifacts = {"device.json": _json_bytes(details)}
            if include_screenshot:
                artifacts["screenshot.png"] = self.adb.screenshot(serial)
            if include_logcat:
                artifacts["logcat.txt"] = self.adb.logcat(serial, logcat_lines)[:MAX_LOGCAT_BYTES]
            with self._storage_lock:
                return self.evidence.create_bundle(
                    artifacts,
                    {"source": "evidence_export", "serial": serial, "emulator": self.settings.emulator_name},
                )

    def start_recording(self) -> tuple[str, str]:
        with self._recording_state_lock:
            if self._active_recording is not None:
                raise AdbBusyError("A screen recording is already active")
            if shutil.disk_usage(self.settings.upload_dir).free < MIN_RECORDING_FREE_BYTES:
                raise StorageLimitError("At least 320 MiB of free disk space is required to start a recording")
            lease = self.adb_lock.acquire()
            if lease is None:
                raise AdbBusyError("The emulator is in use by another request")
            try:
                serial = self._select_target()
                recording_id = str(uuid.uuid4())
                remote_path = f"/sdcard/qa-runner-{recording_id}.mp4"
                process = self.adb.start_recording(serial, remote_path)
                timer = threading.Timer(185, self._expire_recording, args=(recording_id,))
                timer.daemon = True
                self._active_recording = {
                    "recording_id": recording_id,
                    "serial": serial,
                    "remote_path": remote_path,
                    "process": process,
                    "lease": lease,
                    "timer": timer,
                }
                timer.start()
                return recording_id, serial
            except Exception:
                lease.release()
                raise

    def stop_recording(self, recording_id: str) -> str:
        with self._recording_state_lock:
            active = self._active_recording
            if active is None or active["recording_id"] != recording_id:
                completed = self._completed_recordings.get(recording_id)
                if completed:
                    return completed
                raise ApiError(404, "recording_not_found", "No active recording has that ID")
            active["timer"].cancel()
            try:
                details = {"serial": active["serial"], "configured_name": self.settings.emulator_name}
                logcat = None
                collection_errors = []
                try:
                    details = self._emulator_details(active["serial"])
                except AdbCommandError:
                    collection_errors.append("device_details_unavailable")
                try:
                    logcat = self.adb.logcat(active["serial"], 500)[:MAX_LOGCAT_BYTES]
                except AdbCommandError:
                    collection_errors.append("logcat_unavailable")
                recording = self.adb.stop_recording(active["serial"], active["remote_path"], active["process"])
                artifacts = {"recording.mp4": recording, "device.json": _json_bytes(details)}
                if logcat is not None:
                    artifacts["logcat.txt"] = logcat
                with self._storage_lock:
                    evidence_id = self.evidence.create_bundle(
                        artifacts,
                        {
                            "source": "screen_recording",
                            "serial": active["serial"],
                            "recording_id": recording_id,
                            "collection_errors": collection_errors,
                        },
                    )
                self._completed_recordings[recording_id] = evidence_id
                if len(self._completed_recordings) > 1000:
                    self._completed_recordings.pop(next(iter(self._completed_recordings)))
                return evidence_id
            finally:
                self._active_recording = None
                active["lease"].release()

    def recording_status(self, recording_id: str) -> dict:
        with self._recording_state_lock:
            active = self._active_recording
            if active is not None and active["recording_id"] == recording_id:
                return {
                    "status": "recording",
                    "recording_id": recording_id,
                    "serial": active["serial"],
                    "max_duration_seconds": 180,
                }
            evidence_id = self._completed_recordings.get(recording_id)
            if evidence_id:
                return {
                    "status": "stopped",
                    "recording_id": recording_id,
                    "evidence_id": evidence_id,
                    "download_url": f"/api/v1/evidence/{evidence_id}.zip",
                }
        raise ApiError(404, "recording_not_found", "Recording ID not found")

    def _expire_recording(self, recording_id: str) -> None:
        try:
            self.stop_recording(recording_id)
            logger.info("screen recording reached its maximum duration recording_id=%s", recording_id)
        except ApiError:
            return
        except Exception:
            logger.exception("screen recording cleanup failed recording_id=%s", recording_id)


def _json_bytes(value: dict) -> bytes:
    return (json.dumps(value, sort_keys=True, indent=2) + "\n").encode("utf-8")


def _valid_uuid(value: str) -> bool:
    try:
        return str(uuid.UUID(value)) == value.lower()
    except (ValueError, AttributeError):
        return False


def make_handler(app: RunnerApplication) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "YuJian-QA-Runner"
        sys_version = ""

        def setup(self) -> None:
            super().setup()
            self.connection.settimeout(30)

        def log_message(self, fmt: str, *args) -> None:
            logger.info("http client=%s %s", self.client_address[0], fmt % args)

        def do_GET(self) -> None:
            self._dispatch("GET")

        def do_POST(self) -> None:
            self._dispatch("POST")

        def do_PUT(self) -> None:
            self._dispatch("PUT")

        def do_DELETE(self) -> None:
            self._dispatch("DELETE")

        def _dispatch(self, method: str) -> None:
            try:
                parsed = urlsplit(self.path)
                path = parsed.path
                if method == "GET" and path == "/health":
                    self._send_json(200, {"status": "ok", "service": "qa-runner", "version": __version__})
                    return
                self._require_auth()

                if method == "GET" and path == "/api/v1/device":
                    self._send_json(200, app.device_payload())
                    return
                match = re.fullmatch(r"/api/v1/recognition-result-handoff/jobs/([0-9a-f-]{36})", path)
                if method == "GET" and match:
                    self._send_json(200, app.androidtest_jobs.get(match.group(1)))
                    return
                if method == "GET" and path == "/api/v1/emulator":
                    self._send_json(200, app.emulator_payload())
                    return
                if method == "GET" and path == "/api/v1/logcat":
                    lines = self._logcat_line_count(parsed.query)
                    with app._adb_lease():
                        serial = app._select_target()
                        output = app.adb.logcat(serial, lines)[:MAX_LOGCAT_BYTES]
                    self._send_bytes(200, output, "text/plain; charset=utf-8")
                    return
                if method == "GET" and path == "/api/v1/screenshot":
                    image, evidence_id = app.capture_screenshot()
                    self._send_bytes(200, image, "image/png", {"X-Evidence-ID": evidence_id})
                    return
                match = re.fullmatch(r"/api/v1/evidence/([0-9a-fA-F-]{36})\.zip", path)
                if method == "GET" and match:
                    self._send_evidence_zip(match.group(1))
                    return
                if method == "POST" and path == "/api/v1/apk":
                    self._upload_apk()
                    return
                if method == "POST" and path == "/api/v1/recognition-result-handoff/jobs":
                    self._start_fixed_androidtest_job()
                    return
                match = re.fullmatch(r"/api/v1/apk/([0-9a-fA-F-]{36})/install", path)
                if method == "POST" and match:
                    self._install_apk(match.group(1))
                    return
                if method == "POST" and path in {"/api/v1/app/start", "/api/v1/app/stop"}:
                    self._control_app(path)
                    return
                if method == "POST" and path == "/api/v1/recording/start":
                    self._start_recording()
                    return
                match = re.fullmatch(r"/api/v1/recording/([0-9a-fA-F-]{36})", path)
                if method == "GET" and match:
                    self._recording_status(match.group(1))
                    return
                match = re.fullmatch(r"/api/v1/recording/([0-9a-fA-F-]{36})/stop", path)
                if method == "POST" and match:
                    self._stop_recording(match.group(1))
                    return
                if method == "POST" and path == "/api/v1/evidence":
                    self._create_evidence()
                    return
                self._send_json(404, {"error": {"code": "not_found", "message": "Route not found"}})
            except ApiError as exc:
                self._send_json(exc.status, {"error": {"code": exc.code, "message": exc.message}})
            except AdbBusyError:
                self._send_json(423, {"error": {"code": "adb_busy", "message": "The emulator is currently locked by another operation"}})
            except DeviceUnavailableError:
                self._send_json(409, {"error": {"code": "device_unavailable", "message": "No configured online Android emulator is available"}})
            except AmbiguousDeviceError:
                self._send_json(409, {"error": {"code": "ambiguous_emulators", "message": "Configure QA_RUNNER_DEVICE_SERIAL when multiple emulators are online"}})
            except AdbTimeoutError:
                self._send_json(504, {"error": {"code": "adb_timeout", "message": "Android Debug Bridge operation timed out"}})
            except AdbCommandError:
                self._send_json(502, {"error": {"code": "adb_failed", "message": "Android Debug Bridge operation failed"}})
            except StorageLimitError:
                self._send_json(507, {"error": {"code": "insufficient_storage", "message": "Runner storage is below the required safety reserve"}})
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception:
                logger.exception("unhandled API error method=%s path=%s", method, urlsplit(self.path).path)
                self._send_json(500, {"error": {"code": "internal_error", "message": "Internal server error"}})

        def _require_auth(self) -> None:
            values = self.headers.get_all("Authorization", [])
            if len(values) != 1:
                raise ApiError(401, "unauthorized", "Bearer token required")
            scheme, separator, supplied = values[0].partition(" ")
            if not separator or scheme.lower() != "bearer" or not supplied or " " in supplied:
                raise ApiError(401, "unauthorized", "Bearer token required")
            try:
                matches = hmac.compare_digest(app.settings.token.encode("ascii"), supplied.encode("ascii"))
            except UnicodeEncodeError:
                matches = False
            if not matches:
                raise ApiError(401, "unauthorized", "Bearer token invalid")

        def _content_length(self, maximum: int) -> int:
            if self.headers.get("Transfer-Encoding"):
                raise ApiError(400, "invalid_request", "Transfer-Encoding is not supported")
            values = self.headers.get_all("Content-Length", [])
            if len(values) != 1:
                raise ApiError(411, "length_required", "Content-Length header required")
            try:
                length = int(values[0])
            except ValueError as exc:
                raise ApiError(400, "invalid_request", "Invalid Content-Length") from exc
            if length < 0:
                raise ApiError(400, "invalid_request", "Invalid Content-Length")
            if length > maximum:
                raise ApiError(413, "payload_too_large", "Request body exceeds the configured limit")
            return length

        def _json_body(self, required: bool = True) -> dict:
            values = self.headers.get_all("Content-Length", [])
            if not values and not required:
                return {}
            length = self._content_length(MAX_JSON_BYTES)
            if length == 0 and not required:
                return {}
            if self.headers.get_content_type() != "application/json":
                raise ApiError(415, "unsupported_media_type", "Content-Type must be application/json")
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ApiError(400, "invalid_json", "Request body must be valid JSON") from exc
            if not isinstance(payload, dict):
                raise ApiError(400, "invalid_json", "Request body must be a JSON object")
            return payload

        def _upload_apk(self) -> None:
            if self.headers.get_content_type() not in {"application/vnd.android.package-archive", "application/octet-stream"}:
                raise ApiError(415, "unsupported_media_type", "APK upload requires an Android package or octet-stream content type")
            length = self._content_length(app.settings.max_apk_bytes)
            if length < 4:
                raise ApiError(400, "invalid_apk", "Uploaded file is too small to be an APK")
            with app._recording_state_lock:
                if app._active_recording is not None:
                    raise ApiError(423, "recording_active", "APK upload is paused while a screen recording holds the emulator")
                with app._storage_lock:
                    app.prune_uploads()
                    if shutil.disk_usage(app.settings.upload_dir).free < length + APK_FREE_SPACE_RESERVE:
                        raise StorageLimitError("Insufficient free disk space for APK upload")
                    fd, temp_name = tempfile.mkstemp(prefix=".upload-", suffix=".part", dir=app.settings.upload_dir)
                    temp_path = Path(temp_name)
                    digest = hashlib.sha256()
                    remaining = length
                    first_bytes = b""
                    try:
                        with os.fdopen(fd, "wb") as output:
                            while remaining:
                                block = self.rfile.read(min(1024 * 1024, remaining))
                                if not block:
                                    raise ApiError(400, "incomplete_upload", "Request body ended before Content-Length bytes were received")
                                if not first_bytes:
                                    first_bytes = block[:4]
                                output.write(block)
                                digest.update(block)
                                remaining -= len(block)
                        if first_bytes[:2] != b"PK" or not zipfile.is_zipfile(temp_path):
                            raise ApiError(400, "invalid_apk", "Uploaded file is not a valid APK ZIP archive")
                        upload_id = str(uuid.uuid4())
                        destination = app.settings.upload_dir / f"{upload_id}.apk"
                        os.chmod(temp_path, 0o640)
                        os.replace(temp_path, destination)
                        self._send_json(201, {"upload_id": upload_id, "size_bytes": length, "sha256": digest.hexdigest()})
                    finally:
                        temp_path.unlink(missing_ok=True)

        def _start_fixed_androidtest_job(self) -> None:
            payload = self._json_body()
            job, started = app.androidtest_jobs.submit(payload)
            job["reused"] = not started
            self._send_json(202 if started else 200, job)

        def _install_apk(self, upload_id: str) -> None:
            if not UUID_RE.fullmatch(upload_id):
                raise ApiError(400, "invalid_upload_id", "Upload ID must be a UUID")
            path = app.settings.upload_dir / f"{upload_id}.apk"
            if not path.is_file() or path.is_symlink():
                raise ApiError(404, "upload_not_found", "Uploaded APK not found")
            with app._adb_lease():
                serial = app._select_target()
                app.adb.install(serial, path)
            self._send_json(200, {"status": "installed", "upload_id": upload_id, "serial": serial})

        def _control_app(self, path: str) -> None:
            payload = self._json_body()
            if set(payload) - {"package", "activity"}:
                raise ApiError(400, "invalid_request", "Only package and activity fields are accepted")
            package = payload.get("package")
            if not isinstance(package, str) or not PACKAGE_RE.fullmatch(package):
                raise ApiError(400, "invalid_package", "A valid Android package name is required")
            activity = payload.get("activity")
            if activity is not None and (not isinstance(activity, str) or not ACTIVITY_RE.fullmatch(activity)):
                raise ApiError(400, "invalid_activity", "Activity may contain only letters, digits, dot, underscore, and dollar sign")
            if isinstance(activity, str) and not activity.startswith(".") and "." in activity and not activity.startswith(package + "."):
                raise ApiError(400, "invalid_activity", "Fully qualified Activity must belong to the requested package")
            with app._adb_lease():
                serial = app._select_target()
                if path.endswith("/start"):
                    app.adb.start_app(serial, package, activity)
                    result = {"status": "started", "package": package, "serial": serial}
                else:
                    app.adb.stop_app(serial, package)
                    result = {"status": "stopped", "package": package, "serial": serial}
            self._send_json(200, result)

        def _start_recording(self) -> None:
            payload = self._json_body(required=False)
            if payload:
                raise ApiError(400, "invalid_request", "Recording start does not accept options")
            recording_id, serial = app.start_recording()
            self._send_json(202, {"status": "recording", "recording_id": recording_id, "serial": serial, "max_duration_seconds": 180})

        def _stop_recording(self, recording_id: str) -> None:
            if not UUID_RE.fullmatch(recording_id):
                raise ApiError(400, "invalid_recording_id", "Recording ID must be a UUID")
            evidence_id = app.stop_recording(recording_id)
            self._send_json(200, {"status": "stopped", "evidence_id": evidence_id, "download_url": f"/api/v1/evidence/{evidence_id}.zip"})

        def _recording_status(self, recording_id: str) -> None:
            if not UUID_RE.fullmatch(recording_id):
                raise ApiError(400, "invalid_recording_id", "Recording ID must be a UUID")
            self._send_json(200, app.recording_status(recording_id))

        def _create_evidence(self) -> None:
            payload = self._json_body(required=False)
            if set(payload) - {"include_screenshot", "include_logcat", "logcat_lines"}:
                raise ApiError(400, "invalid_request", "Unsupported evidence options")
            include_screenshot = payload.get("include_screenshot", True)
            include_logcat = payload.get("include_logcat", True)
            if not isinstance(include_screenshot, bool) or not isinstance(include_logcat, bool):
                raise ApiError(400, "invalid_request", "Evidence inclusion flags must be booleans")
            if not include_screenshot and not include_logcat:
                raise ApiError(400, "invalid_request", "Evidence must include a screenshot or logcat")
            lines = payload.get("logcat_lines", 500)
            if not isinstance(lines, int) or isinstance(lines, bool) or lines < 1 or lines > MAX_LOGCAT_LINES:
                raise ApiError(400, "invalid_request", f"logcat_lines must be between 1 and {MAX_LOGCAT_LINES}")
            evidence_id = app.create_evidence(include_screenshot, include_logcat, lines)
            self._send_json(201, {"evidence_id": evidence_id, "download_url": f"/api/v1/evidence/{evidence_id}.zip"})

        def _send_evidence_zip(self, evidence_id: str) -> None:
            with app._storage_lock:
                archive = app.evidence.export_zip(evidence_id)
                if archive is None:
                    raise ApiError(404, "evidence_not_found", "Evidence bundle not found")
                try:
                    self._send_file(200, archive, "application/zip", {"Content-Disposition": f'attachment; filename="evidence-{evidence_id}.zip"'})
                finally:
                    archive.unlink(missing_ok=True)

        def _logcat_line_count(self, query: str) -> int:
            params = parse_qs(query, keep_blank_values=True)
            if set(params) - {"lines"} or len(params.get("lines", [])) > 1:
                raise ApiError(400, "invalid_request", "Only one lines query parameter is supported")
            raw = params.get("lines", ["500"])[0]
            try:
                lines = int(raw)
            except ValueError as exc:
                raise ApiError(400, "invalid_request", "lines must be an integer") from exc
            if not 1 <= lines <= MAX_LOGCAT_LINES:
                raise ApiError(400, "invalid_request", f"lines must be between 1 and {MAX_LOGCAT_LINES}")
            return lines

        def _send_json(self, status: int, payload: dict, extra_headers: dict | None = None) -> None:
            body = _json_bytes(payload)
            self._send_bytes(status, body, "application/json; charset=utf-8", extra_headers)

        def _send_bytes(self, status: int, body: bytes, content_type: str, extra_headers: dict | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if extra_headers:
                for name, value in extra_headers.items():
                    self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def _send_file(self, status: int, path: Path, content_type: str, extra_headers: dict | None = None) -> None:
            size = path.stat().st_size
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(size))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if extra_headers:
                for name, value in extra_headers.items():
                    self.send_header(name, value)
            self.end_headers()
            with path.open("rb") as source:
                while block := source.read(1024 * 1024):
                    self.wfile.write(block)

    return Handler
