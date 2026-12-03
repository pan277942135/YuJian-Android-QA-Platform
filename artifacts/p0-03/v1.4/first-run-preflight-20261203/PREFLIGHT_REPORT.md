# Yujian_App V1.4 API36 E2E — Preflight Blocker Report

- Task: `YUJIAN_V14_FIRST_REAL_RECOGNITION_E2E_SINGLE_RUN`
- Observed: `2026-12-03T09:58:11Z`
- Final task status: `INFRA_BLOCKED`
- QA Platform Main: `707784a63e59468b60793f040dd4d81bbd595c82` (detached at remote Main; no branch created)
- Product Source SHA: `3f45dac423947120a12709df9d41a11f01f456fe`

## Completed preflight

- Retrieved the exact Library Manifest, SHA256SUMS file, and 12 Sediment chunks by their recorded File IDs. All 12 chunk sizes/SHA256 values matched the manifest and SHA256SUMS.
- Reassembled the original ZIP without transformation: **200,666,715 bytes**, SHA256 `89d7fc45fea21767f484df1b3b67c98fd2ffb37ccf8f7ae475794096fc859b22`; ZIP CRC passed.
- App APK verified: **200,151,991 bytes**, SHA256 `125e86f388484993e0ddd18ddd9d6c95f2efa6e7ef2984043b6a1b709b50e0ce`; application ID `com.yujian.ai.uiv2`, versionCode 6, versionName `2.3.3-orb-wake-v1.1-20261103`.
- AndroidTest APK verified: **4,664,613 bytes**, SHA256 `a49bf6f3af3ce2a94ad410da2251b2630d83ab6862c9e0505202f916e1eb5da8`; application ID `com.yujian.ai.uiv2.test`, runner `androidx.test.runner.AndroidJUnitRunner`, target `com.yujian.ai.uiv2`.
- App `model_release_contract.build_sha` equals the frozen Source SHA. The fixed test method exists in the APK DEX and source. Its MediaStore fixture hash matches the checked-in expected hash. No GitHub Artifact Blob was downloaded and no APK was rebuilt or modified.
- Current `GET /health` returned HTTP 200 with default TLS verification; the service reported **0.1.0**, while this run requires **0.1.3**. Authenticated `/api/v1/device` and `/api/v1/emulator` returned HTTP 200 for online `emulator-5554`, Android 16/API 36.
- The exact 0.1.3 candidate package from QA Platform Main was SHA256-verified (tar.gz 91,685 bytes; deployment ZIP 93,047 bytes). It was not deployed.

## Stop reason

This Cloud runtime has no outbound VM identity, no `gcloud`, no SSH agent, and no SSH identity file. The live `/opt/qa-runner/current`, systemd ExecStart, process cwd/module path, and live VERSION cannot be inspected. The required 0.1.2 rollback point cannot be saved, so the authorized upgrade to 0.1.3 cannot be performed safely. **No test Job was created, no App APK was uploaded or installed, and no recording/test began.**

Static review also found that the 0.1.3 Job worker does not bind recording start/stop to the Job, does not start continuous Logcat before instrumentation, and its required checks omit `T13_60S_DEADLINE`; the fixed test waits up to 90 seconds. The Job schema does not accept a pre-generated run/attempt ID. These gaps are listed separately in `TEST_HARNESS_AUDIT.json` and `FAILURE_REGISTER.json`.

## Minimum unblock

1. Make an existing authorized VM management identity and supported route available to this Cloud runtime. Do not send a token or private key in chat.
2. Add the fixed Job-bound recording and pretest Logcat lifecycle, and require the existing T13 60-second check in Job validation; then repackage and SHA-verify the Runner candidate.
3. Verify the live install path, systemd ExecStart, process cwd, loaded module path, VERSION and `/health` all identify Runner 0.1.3. Preserve the existing 0.1.2 rollback point.
4. Only then create the single documented fixed Job; do not run a second Job or retry the UI test.

No Evidence ZIP is presented as test evidence because there is no Job. `PREFLIGHT_BUNDLE.zip` is a checksummed preflight-only bundle and contains no APK binary, Token, Logcat, screenshot, or MP4.

## Governance and history

The initial workspace checkout was local branch `work` at `5802f61c5d379f7fd9278ff9bc3b23c7e6fd41d6`; after checking the remote Main SHA it was safely aligned as detached HEAD at `707784a63e59468b60793f040dd4d81bbd595c82`. No new branch was created, no tracked source was changed, and pre-existing untracked R1/R2 evidence remains in place. The workspace contains no `AGENTS.md`, `WORK_EXECUTION_STATE.json`, or Admission state file. No Goal completion/block operation was issued; the current Main report says keep the V1.4 Goal ACTIVE.
