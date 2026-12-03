"""Idempotent execution of the single approved YuJian API 36 AndroidTest."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import tarfile
import threading
import time
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from .adb import AdbClient
from .errors import AdbBusyError, AdbCommandError, AmbiguousDeviceError, DeviceUnavailableError, ApiError
from .evidence import EvidenceStore
from .locking import AdbExclusiveLock


FIXED_TEST_CLASS = "com.yujian.ai.RecognitionResultHandoffProductionNavigationTest"
FIXED_TEST_METHOD = "hostedApi36HomePickerAutoRecognitionCompletesResultHandoff"
FIXED_TEST_PACKAGE = "com.yujian.ai.uiv2.test"
FIXED_TEST_RUNNER = "androidx.test.runner.AndroidJUnitRunner"
APP_PACKAGE = "com.yujian.ai.uiv2"
JOB_TIMEOUT_SECONDS = 20 * 60
JOB_ID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SOURCE_SHA_RE = re.compile(r"^[0-9a-f]{40}$")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json_bytes(value: dict[str, Any]) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


class FixedAndroidTestJobs:
    """Persisted idempotency and result store for the one fixed instrumentation test."""

    def __init__(
        self,
        upload_dir: Path,
        adb: AdbClient,
        adb_lock: AdbExclusiveLock,
        evidence: EvidenceStore,
        select_unique_emulator: Callable[[], str],
        emulator_details: Callable[[str], dict[str, Any]],
    ):
        self.upload_dir = Path(upload_dir)
        self.root = self.upload_dir / "androidtest-jobs"
        self.root.mkdir(parents=True, exist_ok=True, mode=0o750)
        self.adb = adb
        self.adb_lock = adb_lock
        self.evidence = evidence
        self.select_unique_emulator = select_unique_emulator
        self.emulator_details = emulator_details
        self._lock = threading.RLock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._workers: dict[str, threading.Thread] = {}
        self._load_existing()

    def _path(self, job_id: str) -> Path:
        return self.root / f"{job_id}.json"

    def _save_locked(self, state: dict[str, Any]) -> None:
        state["updated_at"] = _utc_now()
        target = self._path(state["job_id"])
        temporary = target.with_suffix(".json.tmp")
        with temporary.open("w", encoding="utf-8") as output:
            json.dump(state, output, ensure_ascii=False, sort_keys=True, indent=2)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.chmod(temporary, 0o640)
        os.replace(temporary, target)

    def _load_existing(self) -> None:
        for item in self.root.glob("*.json"):
            if item.is_symlink() or not item.is_file() or not JOB_ID_RE.fullmatch(item.stem):
                continue
            try:
                state = json.loads(item.read_text(encoding="utf-8"))
                if state.get("job_id") != item.stem or not isinstance(state.get("request"), dict):
                    continue
            except (OSError, json.JSONDecodeError):
                continue
            if state.get("status") in {"queued", "running"}:
                state["status"] = "failed"
                state["finished_at"] = _utc_now()
                state["result"] = {
                    "status": "FAIL",
                    "failure_code": "RUNNER_RESTARTED_DURING_JOB",
                    "first_failure_node": "runner_process_restart",
                    "diagnostic": "The previous Runner process stopped while this Job was active; it was not relaunched.",
                }
                self._save_locked(state)
            self._jobs[item.stem] = state

    def submit(self, payload: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        required = {
            "job_id", "source_sha", "ci_run_id", "artifact_id",
            "app_upload_id", "app_sha256", "test_upload_id", "test_sha256",
        }
        if set(payload) != required:
            raise ApiError(400, "invalid_request", "The fixed recognition Job requires the exact documented fields")
        job_id = payload.get("job_id")
        if not isinstance(job_id, str) or not JOB_ID_RE.fullmatch(job_id):
            raise ApiError(400, "invalid_job_id", "job_id must be a lowercase UUID idempotency key")
        if not isinstance(payload.get("source_sha"), str) or not SOURCE_SHA_RE.fullmatch(payload["source_sha"]):
            raise ApiError(400, "invalid_source_sha", "source_sha must be a full 40-character commit SHA")
        for key in ("app_sha256", "test_sha256"):
            if not isinstance(payload.get(key), str) or not SHA256_RE.fullmatch(payload[key]):
                raise ApiError(400, "invalid_apk_sha256", f"{key} must be a 64-character SHA-256")
        for key in ("ci_run_id", "artifact_id"):
            if not isinstance(payload.get(key), str) or not re.fullmatch(r"[0-9]{1,20}", payload[key]):
                raise ApiError(400, "invalid_artifact_identity", f"{key} must be a numeric CI artifact identity")
        app_path = self._verified_upload(payload.get("app_upload_id"), payload["app_sha256"])
        test_path = self._verified_upload(payload.get("test_upload_id"), payload["test_sha256"])
        if app_path == test_path:
            raise ApiError(400, "invalid_apk_pair", "App and AndroidTest APK uploads must be distinct")

        normalized_request = {
            "source_sha": payload["source_sha"],
            "ci_run_id": payload["ci_run_id"],
            "artifact_id": payload["artifact_id"],
            "app_upload_id": payload["app_upload_id"],
            "app_sha256": payload["app_sha256"],
            "app_bytes": app_path.stat().st_size,
            "test_upload_id": payload["test_upload_id"],
            "test_sha256": payload["test_sha256"],
            "test_bytes": test_path.stat().st_size,
            "test_class": FIXED_TEST_CLASS,
            "test_method": FIXED_TEST_METHOD,
            "timeout_seconds": JOB_TIMEOUT_SECONDS,
        }
        with self._lock:
            existing = self._jobs.get(job_id)
            if existing is not None:
                if existing.get("request") != normalized_request:
                    raise ApiError(409, "job_id_conflict", "This job_id is already bound to a different APK pair or source SHA")
                return self._public_state(existing), False
            state = {
                "schema_version": 1,
                "job_id": job_id,
                "status": "queued",
                "created_at": _utc_now(),
                "request": normalized_request,
                "result": None,
                "evidence_id": None,
            }
            self._jobs[job_id] = state
            self._save_locked(state)
            worker = threading.Thread(
                target=self._execute,
                args=(job_id, app_path, test_path),
                name=f"recognition-job-{job_id[:8]}",
                daemon=True,
            )
            self._workers[job_id] = worker
            worker.start()
            return self._public_state(state), True

    def _verified_upload(self, upload_id: Any, expected_sha256: str) -> Path:
        if not isinstance(upload_id, str) or not JOB_ID_RE.fullmatch(upload_id):
            raise ApiError(400, "invalid_upload_id", "APK upload IDs must be lowercase UUIDs")
        path = self.upload_dir / f"{upload_id}.apk"
        if path.is_symlink() or not path.is_file():
            raise ApiError(404, "upload_not_found", "One of the fixed Job APK uploads is missing")
        digest = hashlib.sha256()
        with path.open("rb") as source:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(block)
        if not zipfile.is_zipfile(path) or digest.hexdigest() != expected_sha256:
            raise ApiError(400, "apk_integrity_failed", "An APK upload failed its ZIP or SHA-256 validation")
        return path

    def get(self, job_id: str) -> dict[str, Any]:
        if not JOB_ID_RE.fullmatch(job_id):
            raise ApiError(400, "invalid_job_id", "Job ID must be a lowercase UUID")
        with self._lock:
            state = self._jobs.get(job_id)
            if state is None:
                raise ApiError(404, "job_not_found", "No AndroidTest Job exists with that ID")
            return self._public_state(state)

    def _public_state(self, state: dict[str, Any]) -> dict[str, Any]:
        return {
            "job_id": state["job_id"],
            "status": state["status"],
            "created_at": state["created_at"],
            "updated_at": state.get("updated_at", state["created_at"]),
            "request": state["request"],
            "result": state.get("result"),
            "evidence_id": state.get("evidence_id"),
            "evidence_url": f"/api/v1/evidence/{state['evidence_id']}.zip" if state.get("evidence_id") else None,
        }

    def _set_state(self, job_id: str, *, status: str | None = None, result: dict[str, Any] | None = None, evidence_id: str | None = None) -> None:
        with self._lock:
            state = self._jobs[job_id]
            if status is not None:
                state["status"] = status
            if result is not None:
                state["result"] = result
            if evidence_id is not None:
                state["evidence_id"] = evidence_id
            self._save_locked(state)

    def _execute(self, job_id: str, app_path: Path, test_path: Path) -> None:
        with self._lock:
            state = self._jobs[job_id]
            state["status"] = "running"
            state["started_at"] = _utc_now()
            self._save_locked(state)
            request = dict(state["request"])

        result: dict[str, Any] = {
            "job_id": job_id,
            "status": "FAIL",
            "failure_code": "JOB_NOT_COMPLETED",
            "first_failure_node": "runner_preflight",
            "test_class": FIXED_TEST_CLASS,
            "test_method": FIXED_TEST_METHOD,
            "source_sha": request["source_sha"],
            "ci_run_id": request["ci_run_id"],
            "artifact_id": request["artifact_id"],
            "app_sha256": request["app_sha256"],
            "app_bytes": request["app_bytes"],
            "test_sha256": request["test_sha256"],
            "test_bytes": request["test_bytes"],
            "attempt_id": None,
            "last_successful_node": None,
            "stage_timestamps": [],
            "diagnostic": None,
        }
        artifacts: dict[str, bytes] = {"job-result.json": b""}
        serial: str | None = None
        lease = self.adb_lock.acquire()
        if lease is None:
            result.update(failure_code="DEVICE_BUSY", diagnostic="The emulator is exclusively held by another Runner operation.")
        else:
            try:
                result["first_failure_node"] = "device_selection"
                serial = self.select_unique_emulator()
                result["first_failure_node"] = "device_inspection"
                device = self.emulator_details(serial)
                result["device"] = device
                if device.get("api_level") != "36" or device.get("is_emulator") is not True:
                    result.update(failure_code="DEVICE_NOT_API36_EMULATOR", first_failure_node="api36_emulator_gate", diagnostic="The unique online target is not an API 36 Android emulator.")
                else:
                    result["first_failure_node"] = "app_apk_install"
                    self.adb.install(serial, app_path)
                    if not self.adb.package_path(serial, APP_PACKAGE).startswith("package:"):
                        raise AdbCommandError("Installed App APK did not register the fixed package")
                    result["first_failure_node"] = "androidtest_apk_install"
                    self.adb.install(serial, test_path)
                    if not self.adb.package_path(serial, FIXED_TEST_PACKAGE).startswith("package:"):
                        raise AdbCommandError("Installed AndroidTest APK did not register the fixed test package")
                    result["first_failure_node"] = "instrumentation_test"
                    run = self.adb.run_fixed_recognition_handoff_test(serial, JOB_TIMEOUT_SECONDS)
                    output = run["output"]
                    artifacts["instrumentation.txt"] = output[:8 * 1024 * 1024]
                    timed_out = bool(run["timed_out"])
                    return_code = run["return_code"]
                    passed = (
                        not timed_out
                        and return_code == 0
                        and b"INSTRUMENTATION_CODE: 0" in output
                        and re.search(rb"OK \(1 test\)", output) is not None
                    )
                    result.update(
                        status="PASS" if passed else "FAIL",
                        failure_code=None if passed else ("ANDROIDTEST_TIMEOUT" if timed_out else "ANDROIDTEST_ASSERTION_OR_INSTRUMENTATION_FAILURE"),
                        first_failure_node=None if passed else "instrumentation_test",
                        instrumentation_return_code=return_code,
                        timed_out=timed_out,
                        last_successful_node=None,
                        diagnostic="The fixed AndroidTest method completed successfully." if passed else "The fixed AndroidTest method did not report one passing instrumentation test.",
                    )
                    if timed_out:
                        for name, capture in (("last_anr.txt", self.adb.capture_last_anr), ("thread_stacks.txt", self.adb.capture_app_thread_stacks)):
                            try:
                                artifacts[name] = capture(serial)[:4 * 1024 * 1024]
                            except Exception as exc:  # diagnostic collection is best effort
                                result.setdefault("evidence_collection_errors", []).append(f"{name}:{type(exc).__name__}")
                    if result.get("status") == "PASS":
                        result["first_failure_node"] = "app_runtime_evidence_capture"
                    try:
                        tar_evidence = self.adb.pull_fixed_recognition_evidence(serial)
                        app_zip, app_observations = self._safe_app_evidence_zip(tar_evidence)
                        artifacts["app-evidence.zip"] = app_zip
                        result.update(app_observations)
                    except Exception as exc:
                        result.setdefault("evidence_collection_errors", []).append(f"app_evidence:{type(exc).__name__}")
                    if result.get("status") == "PASS":
                        result["first_failure_node"] = "device_evidence_capture"
                self._capture_device_evidence(serial, artifacts, result)
                trace = self._read_attempt_trace(
                    artifacts.get("app-evidence.zip", b""),
                    artifacts.get("logcat.txt", b""),
                )
                result.update({key: value for key, value in trace.items() if key != "first_failure_node"})
                if trace.get("first_failure_node") is not None:
                    result["first_failure_node"] = trace["first_failure_node"]
                elif result.get("status") == "PASS":
                    result["first_failure_node"] = None
                production_trace = trace.get("production_trace") or {}
                if result.get("status") == "PASS" and production_trace.get("validation_errors"):
                    result.update(
                        status="FAIL",
                        failure_code="PRODUCTION_EVIDENCE_INVALID",
                        first_failure_node="production_evidence_validation",
                        diagnostic="Instrumentation returned PASS, but its Job-bound production trace is incomplete or inconsistent.",
                    )
                if result.get("status") == "PASS" and not result.get("attempt_id"):
                    result.update(
                        status="FAIL",
                        failure_code="ATTEMPT_EVIDENCE_MISSING",
                        first_failure_node="attempt_evidence_validation",
                        diagnostic="Instrumentation passed, but app evidence did not identify its Recognition Attempt.",
                    )
                elif result.get("status") == "PASS" and not {"screenshot.png", "logcat.txt", "app-evidence.zip"}.issubset(artifacts):
                    result.update(
                        status="FAIL",
                        failure_code="REQUIRED_EVIDENCE_MISSING",
                        first_failure_node="device_evidence_capture",
                        diagnostic="Instrumentation passed, but screenshot, Logcat, or production app evidence is missing.",
                    )
            except DeviceUnavailableError:
                result.update(failure_code="DEVICE_UNAVAILABLE", first_failure_node="device_selection", diagnostic="No unique online API 36 emulator was available.")
            except AmbiguousDeviceError:
                result.update(failure_code="AMBIGUOUS_DEVICE", first_failure_node="device_selection", diagnostic="More than one online emulator was detected; no device was selected.")
            except AdbBusyError:
                result.update(failure_code="DEVICE_BUSY", first_failure_node="device_lock", diagnostic="The emulator is exclusively held by another Runner operation.")
            except Exception as exc:
                result.update(
                    status="FAIL",
                    failure_code="RUNNER_EXECUTION_ERROR",
                    first_failure_node=result.get("first_failure_node") or "runner_execution",
                    diagnostic=f"{type(exc).__name__}: {str(exc)[:512]}",
                )
                if serial:
                    self._capture_device_evidence(serial, artifacts, result)
            finally:
                if serial:
                    for package in (FIXED_TEST_PACKAGE, APP_PACKAGE):
                        try:
                            self.adb.stop_app(serial, package)
                        except Exception as exc:
                            result.setdefault("cleanup_errors", []).append(f"{package}:{type(exc).__name__}")
                lease.release()

        artifacts["job-result.json"] = _json_bytes(result)
        metadata = {
            "source": "fixed_androidtest_job",
            "job_id": job_id,
            "test_class": FIXED_TEST_CLASS,
            "test_method": FIXED_TEST_METHOD,
            "source_sha": request["source_sha"],
            "ci_run_id": request["ci_run_id"],
            "artifact_id": request["artifact_id"],
            "app_sha256": request["app_sha256"],
            "test_sha256": request["test_sha256"],
            "attempt_id": result.get("attempt_id"),
            "result": result["status"],
        }
        try:
            evidence_id = self.evidence.create_bundle(artifacts, metadata)
        except Exception as exc:
            result.update(
                status="FAIL",
                failure_code="EVIDENCE_BUNDLE_CREATION_FAILED",
                diagnostic=f"Evidence bundle could not be written: {type(exc).__name__}",
            )
            evidence_id = None
        with self._lock:
            state = self._jobs[job_id]
            state["status"] = "completed" if result["status"] == "PASS" else "failed"
            state["finished_at"] = _utc_now()
            state["result"] = result
            state["evidence_id"] = evidence_id
            if evidence_id:
                result["evidence_id"] = evidence_id
                result["evidence_url"] = f"/api/v1/evidence/{evidence_id}.zip"
            self._save_locked(state)

    def _capture_device_evidence(self, serial: str, artifacts: dict[str, bytes], result: dict[str, Any]) -> None:
        for name, capture in (("screenshot.png", self.adb.screenshot), ("logcat.txt", lambda target: self.adb.logcat(target, 5000))):
            try:
                artifacts[name] = capture(serial)
            except Exception as exc:
                result.setdefault("evidence_collection_errors", []).append(f"{name}:{type(exc).__name__}")

    @staticmethod
    def _safe_app_evidence_zip(data: bytes) -> tuple[bytes, dict[str, Any]]:
        if len(data) > 128 * 1024 * 1024:
            raise ValueError("App evidence tar stream exceeds 128 MiB")
        output = io.BytesIO()
        files = []
        seen: set[str] = set()
        total = 0
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive, zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as target:
            for member in archive:
                name = PurePosixPath(member.name)
                if name.is_absolute() or ".." in name.parts or not member.isfile():
                    continue
                normalized = PurePosixPath(*[part for part in name.parts if part not in {"", "."}]).as_posix()
                if not normalized or normalized in seen or len(files) >= 20_000:
                    continue
                if member.size > 32 * 1024 * 1024 or total + member.size > 128 * 1024 * 1024:
                    raise ValueError("App evidence exceeds the safe extraction limit")
                source = archive.extractfile(member)
                if source is None:
                    continue
                content = source.read(member.size + 1)
                if len(content) != member.size:
                    raise ValueError("App evidence tar member length is inconsistent")
                target.writestr(normalized, content)
                seen.add(normalized)
                files.append(normalized)
                total += len(content)
        with zipfile.ZipFile(io.BytesIO(output.getvalue())) as checked:
            if checked.testzip() is not None:
                raise ValueError("App evidence ZIP failed CRC validation")
        return output.getvalue(), {"app_evidence_files": files, "app_evidence_bytes": total}

    @staticmethod
    def _read_attempt_trace(app_zip: bytes, logcat: bytes = b"") -> dict[str, Any]:
        if not app_zip:
            return {"production_trace": {"validation_errors": ["APP_EVIDENCE_ZIP_MISSING"]}}
        report: dict[str, Any] = {}
        runtime_matrix: dict[str, Any] = {}
        stage_timeline: dict[str, Any] = {}
        path_trace: dict[str, Any] = {}
        handoff_trace: dict[str, Any] = {}
        navigation_trace: dict[str, Any] = {}
        stability_report: dict[str, Any] = {}
        qualification_report: dict[str, Any] = {}
        attempt_failure: dict[str, Any] = {}
        model_events: list[dict[str, Any]] = []
        try:
            with zipfile.ZipFile(io.BytesIO(app_zip)) as archive:
                names = archive.namelist()

                def read_json_suffix(suffix: str) -> dict[str, Any]:
                    matches = [name for name in names if name == suffix or name.endswith("/" + suffix)]
                    if not matches:
                        return {}
                    try:
                        value = json.loads(archive.read(matches[0]))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        return {}
                    return value if isinstance(value, dict) else {}

                candidates = [name for name in names if name.endswith("runtime_trace/events.jsonl")]
                events = []
                for name in candidates[:1]:
                    raw = archive.read(name)
                    for line in raw.splitlines()[-20_000:]:
                        try:
                            row = json.loads(line)
                        except (UnicodeDecodeError, json.JSONDecodeError):
                            continue
                        if isinstance(row, dict):
                            events.append(row)
                report_candidates = [name for name in names if name.endswith("production_e2e_test_report.json")]
                if report_candidates:
                    try:
                        report = json.loads(archive.read(report_candidates[0]))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        report = {}
                runtime_matrix = read_json_suffix("runtime_matrix.json")
                stage_timeline = read_json_suffix("stage_timeline.json")
                path_trace = read_json_suffix("path_identity_trace.json")
                handoff_trace = read_json_suffix("result_handoff_trace.json")
                navigation_trace = read_json_suffix("result_navigation_trace.json")
                stability_report = read_json_suffix("result_stability_report.json")
                qualification_report = read_json_suffix("qualification_report.json")
                attempt_failure = read_json_suffix("attempt_failure.json")
                for name in names:
                    if not name.startswith("runtime_trace/attempt_diagnostics/") and "/runtime_trace/attempt_diagnostics/" not in name:
                        continue
                    try:
                        value = json.loads(archive.read(name))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        continue
                    if isinstance(value, dict):
                        model_events.append(value)
        except (OSError, zipfile.BadZipFile):
            return {"production_trace": {"validation_errors": ["APP_EVIDENCE_ZIP_INVALID"]}}
        attempt = next((event.get("attemptId") for event in reversed(events) if isinstance(event.get("attemptId"), str)), None)
        runtime_identity = runtime_matrix.get("identity", {})
        if attempt is None and isinstance(runtime_identity.get("recognitionAttemptId"), str):
            attempt = runtime_identity["recognitionAttemptId"]
        if attempt is None and isinstance(report.get("recognitionAttemptId"), str):
            attempt = report["recognitionAttemptId"]
        if attempt is None and isinstance(attempt_failure.get("attemptId"), str):
            attempt = attempt_failure["attemptId"]
        successful = [event for event in events if event.get("status") == "PASS"]
        failed = [event for event in events if event.get("status") == "FAIL"]
        timestamps = [
            {
                "sequence": event.get("sequence"),
                "event": event.get("event"),
                "status": event.get("status"),
                "elapsed_realtime_ns": event.get("elapsedRealtimeNs"),
            }
            for event in events
        ]
        scene_stages = stage_timeline.get("stages", []) if isinstance(stage_timeline.get("stages"), list) else []
        handoff_events = handoff_trace.get("events", []) if isinstance(handoff_trace.get("events"), list) else []
        qualification_checks = qualification_report.get("checks", []) if isinstance(qualification_report.get("checks"), list) else []
        required_checks = {
            "T04_DETECTOR", "T05_CLASSIFIER", "T06_SLIMSAM", "T07_MASK_GEOMETRY", "T08_PATH_LEDGER",
            "T09_RETURN", "T14_STAGE_SEQUENCE", "T15_STAGE_DURATION", "T16_PRODUCTION_NAVIGATION",
            "T17_HANDOFF_IDENTITY", "T18_NAME_STABLE", "T19_PHOTO_SETTLE", "T20_RESULT_SCENE_HANDOFF",
            "T21_RESULT_INFO_ARRIVAL", "T22_RESULT_SCENE_STABLE", "T23_EVENT_ORDERING",
            "T24_EVENT_IDEMPOTENCY", "T25_RESULT_STABLE", "T26_PLAYBACK", "T27_APK_PROVENANCE",
        }
        check_status = {item.get("id"): item.get("status") for item in qualification_checks if isinstance(item, dict)}
        validation_errors: list[str] = []
        if report.get("status") == "PASS":
            if not attempt:
                validation_errors.append("RECOGNITION_ATTEMPT_ID_MISSING")
            if runtime_identity.get("recognitionAttemptId") != attempt:
                validation_errors.append("RUNTIME_MATRIX_ATTEMPT_ID_MISMATCH")
            if stage_timeline.get("identity", {}).get("recognitionAttemptId") != attempt:
                validation_errors.append("STAGE_TIMELINE_ATTEMPT_ID_MISMATCH")
            if not runtime_matrix.get("firstFrameCommittedTimestampMs"):
                validation_errors.append("PHOTO_FIRST_FRAME_TIMESTAMP_MISSING")
            if runtime_matrix.get("stageCount") != 13 or runtime_matrix.get("stageSequencePass") is not True:
                validation_errors.append("FROZEN_STAGE_SEQUENCE_INVALID")
            if runtime_matrix.get("stageDurationContractPass") is not True or runtime_matrix.get("requiredAnimationBudgetMs") != 6000:
                validation_errors.append("FROZEN_STAGE_DURATION_CONTRACT_INVALID")
            if len(scene_stages) != 13 or any(row.get("attemptId") != attempt for row in scene_stages if isinstance(row, dict)):
                validation_errors.append("SCENE_STAGE_ATTEMPT_TRACE_INCOMPLETE")
            if path_trace.get("status") != "PASS" or not path_trace.get("fullReveal") or not path_trace.get("maskSha256"):
                validation_errors.append("TRUSTED_MASK_OR_FISHPATH_EVIDENCE_MISSING")
            if len(handoff_events) != 5 or any(not isinstance(row, dict) or row.get("attemptId") != attempt for row in handoff_events):
                validation_errors.append("RESULT_HANDOFF_ATTEMPT_TRACE_INCOMPLETE")
            if navigation_trace.get("status") != "PASS" or stability_report.get("status") != "PASS":
                validation_errors.append("RESULT_NAVIGATION_OR_STABILITY_EVIDENCE_MISSING")
            missing_checks = sorted(check for check in required_checks if check_status.get(check) != "PASS")
            if missing_checks:
                validation_errors.append("QUALIFICATION_CHECKS_NOT_PASS:" + ",".join(missing_checks))
        mask_hash = path_trace.get("maskSha256")
        scene_by_id = {
            row.get("stageId"): row for row in scene_stages if isinstance(row, dict) and isinstance(row.get("stageId"), str)
        }
        branch_times: dict[str, dict[str, int]] = {name: {} for name in ("DETECTOR", "CLASSIFIER", "SLIMSAM")}
        draw_receipts: list[dict[str, Any]] = []
        mask_artifact_hash: str | None = None
        for line in logcat.decode("utf-8", errors="replace").splitlines():
            identity_match = re.search(r"\battempt(?:Id)?=([^\s]+)", line)
            if identity_match and attempt and identity_match.group(1) != attempt:
                continue
            branch_match = re.search(r"\b(DETECTOR|CLASSIFIER|SLIMSAM)_(START|END)\b", line)
            uptime_match = re.search(r"\buptime_ms=(\d+)", line)
            if branch_match and uptime_match and (not identity_match or not attempt or identity_match.group(1) == attempt):
                branch_times[branch_match.group(1)][branch_match.group(2).lower() + "_ms"] = int(uptime_match.group(1))
            if "MASK_IDENTITY_CHECK" in line and identity_match and (not attempt or identity_match.group(1) == attempt):
                digest_match = re.search(r"\bactualMaskSha=([0-9a-fA-F]{64})", line)
                if digest_match:
                    mask_artifact_hash = digest_match.group(1).lower()
            if identity_match and attempt and identity_match.group(1) == attempt and any(
                marker in line for marker in ("event_dispatched name=CONTOUR_RENDER_RECEIPT", "event_dispatched name=GOLD_RENDER_RECEIPT")
            ):
                marker = "CONTOUR_RENDER_RECEIPT" if "CONTOUR_RENDER_RECEIPT" in line else "GOLD_RENDER_RECEIPT"
                draw_receipts.append({"receipt": marker, "attempt_id": attempt, "logcat_line": line[-2048:]})
        model_branches = {
            name.lower(): {
                "start_uptime_ms": times.get("start_ms"),
                "end_uptime_ms": times.get("end_ms"),
                "duration_ms": times.get("end_ms", 0) - times.get("start_ms", 0)
                if times.get("start_ms") is not None and times.get("end_ms") is not None else None,
            }
            for name, times in branch_times.items()
        }
        classifier = model_branches["classifier"]
        slim_sam = model_branches["slimsam"]
        parallel_overlap_ms = None
        if all(classifier.get(key) is not None for key in ("start_uptime_ms", "end_uptime_ms")) and all(
            slim_sam.get(key) is not None for key in ("start_uptime_ms", "end_uptime_ms")
        ):
            parallel_overlap_ms = max(
                0,
                min(classifier["end_uptime_ms"], slim_sam["end_uptime_ms"])
                - max(classifier["start_uptime_ms"], slim_sam["start_uptime_ms"]),
            )
        photo_frame_uptime_ms = next(
            (int(match.group(1)) for line in logcat.decode("utf-8", errors="replace").splitlines()
             if "PHOTO_FRAME_COMMITTED" in line and attempt and f"attempt={attempt}" in line
             for match in [re.search(r"\buptime_ms=(\d+)", line)] if match),
            runtime_matrix.get("firstFrameCommittedTimestampMs"),
        )
        fish_gold = scene_by_id.get("FISH_GOLD_PEAK", {})
        name_stage = scene_by_id.get("SPECIES_NAME_REVEAL", {})
        first_result_visible = next(
            (event.get("elapsed_realtime_ns") for event in timestamps if event.get("event") == "RESULT_PAGE_RESUMED_AND_VISIBLE"),
            None,
        )
        if report.get("status") == "PASS":
            for branch_name, branch in model_branches.items():
                if branch.get("start_uptime_ms") is None or branch.get("end_uptime_ms") is None:
                    validation_errors.append("MODEL_BRANCH_TIMING_MISSING:" + branch_name.upper())
            if parallel_overlap_ms is None or parallel_overlap_ms <= 0:
                validation_errors.append("CLASSIFIER_SLIMSAM_PARALLEL_OVERLAP_NOT_PROVEN")
            if mask_artifact_hash is None or mask_artifact_hash != (mask_hash or "").lower():
                validation_errors.append("MASK_ARTIFACT_HASH_NOT_BOUND_TO_PRODUCTION_RESULT")
            if not draw_receipts:
                validation_errors.append("FISH_BODY_FIRST_RENDER_RECEIPT_MISSING")
            if fish_gold.get("stageDurationMs", 0) < 1000 or name_stage.get("stageStartTimestampMs", 0) < (
                fish_gold.get("stageStartTimestampMs", 0) + 1000
            ):
                validation_errors.append("FISH_BODY_ONE_SECOND_STABILITY_BEFORE_NAME_NOT_PROVEN")
            if not any(event.get("substage") == "NAME_STABLE" and event.get("glyphSpeciesName") == "黄骨鱼" for event in handoff_events):
                validation_errors.append("CHINESE_NAME_STABILITY_EVIDENCE_MISSING")
            if first_result_visible is None or not report.get("resultScreenshotSha256"):
                validation_errors.append("RESULT_FIRST_VISIBLE_FRAME_EVIDENCE_MISSING")
        fish_path = {
            "fish_path_id": path_trace.get("fishPathId"),
            "return_path_id": path_trace.get("returnPathId"),
            "mask_sha256": mask_hash,
            "status": path_trace.get("status"),
            "first_draw_receipts": draw_receipts,
            "first_draw_observed": bool(draw_receipts),
        }
        model_events = [row for row in model_events if row.get("attemptId") in {None, attempt}]
        production_trace = {
            "attempt_id": attempt,
            "session_id": runtime_identity.get("recognitionSessionId") or report.get("recognitionSessionId") or attempt_failure.get("recognitionSessionId"),
            "photo_first_frame_timestamp_ms": runtime_matrix.get("firstFrameCommittedTimestampMs"),
            "photo_frame_uptime_ms": photo_frame_uptime_ms,
            "model_branches": model_branches,
            "classifier_slim_sam_parallel_overlap_ms": parallel_overlap_ms,
            "scene_stage_timestamps": [
                {
                    "stage": row.get("stageId"),
                    "attempt_id": row.get("attemptId"),
                    "start_ms": row.get("stageStartTimestampMs"),
                    "end_ms": row.get("stageEndTimestampMs"),
                    "duration_ms": row.get("stageDurationMs"),
                    "required_duration_ms": row.get("requiredDurationMs"),
                }
                for row in scene_stages if isinstance(row, dict)
            ],
            "model_diagnostic_events": model_events,
            "mask": {
                "sha256": mask_hash,
                "artifact_sha256_from_attempt_log": mask_artifact_hash,
                "status": "PASS" if path_trace.get("status") == "PASS" and bool(mask_hash) else "NOT_CONFIRMED",
            },
            "fish_body_stable_stage": {
                "stage": "FISH_GOLD_PEAK",
                "start_ms": fish_gold.get("stageStartTimestampMs"),
                "duration_ms": fish_gold.get("stageDurationMs"),
                "required_duration_ms": fish_gold.get("requiredDurationMs"),
                "name_reveal_start_ms": name_stage.get("stageStartTimestampMs"),
            },
            "fish_path": fish_path,
            "result_handoff_events": [
                {
                    "substage": row.get("substage"),
                    "attempt_id": row.get("attemptId"),
                    "timestamp_ms": row.get("timestamp"),
                    "glyph_name": row.get("glyphSpeciesName"),
                    "glyph_name_stable": row.get("glyphNameStable"),
                    "glyph_reveal_rendered": row.get("glyphRevealRendered"),
                    "accepted": row.get("accepted"),
                }
                for row in handoff_events if isinstance(row, dict)
            ],
            "result_navigation": navigation_trace,
            "result_first_visible_elapsed_realtime_ns": first_result_visible,
            "qualification_check_status": check_status,
            "validation_errors": validation_errors,
        }
        return {
            "attempt_id": attempt,
            "last_successful_node": successful[-1].get("event") if successful else None,
            "first_failure_node": attempt_failure.get("currentStage") or (failed[0].get("event") if failed else None),
            "stage_timestamps": timestamps,
            "production_trace": production_trace,
        }
