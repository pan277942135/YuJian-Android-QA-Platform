# P0-04 V1.4 API36 AndroidTest Job Report

## Scope

Runner 0.1.3 adds one fixed AndroidTest entry for the V1.4 production Home → system photo picker → recognition → Result handoff flow. The endpoint accepts only paired App/Test APK uploads plus their hashes, source SHA, CI run/artifact IDs, and a UUID idempotency key. It does not accept arbitrary commands, test classes, methods, packages, or routes.

## Offline validation

- QA Runner unit/API/component/deployment/TLS/security suite: **49/49 passed** on 2026-12-03.
- Coverage includes paired APK hash verification, fixed-method allowlisting, unique API36 emulator gate, idempotent same-Job replay, retained diagnostic capture on timeout, exclusive-lock release, Job-bound Evidence ZIP checksum validation, structured stage/model/Mask/FishPath parsing, and rejection of a Mask hash that does not bind to the production trace.
- Work client offline checks: **5/5 passed** for same-run pair SHA validation, source SHA mismatch rejection, returned Evidence ZIP binding/checksums, same-Attempt production trace validation across frozen scene stages/model timing/Mask/FishPath/handoff/Result evidence, and fixed test/device identity validation.
- These are offline/fake-ADB checks. They do not prove API36 device behavior, production recognition, real authentication, deployed Runner TLS, or an AndroidTest result.

## Deployment/runtime status

`NOT_DEPLOYED`. The current VM report documents no authorized VM deployment identity. Runtime Job ID: **none**. The fixed AndroidTest endpoint has not been called, and no APK was installed.

The V1.4 candidate is `3f45dac423947120a12709df9d41a11f01f456fe`, CI run `47026650336`, artifact `15682369566`. Work already knows the App APK is 200,151,991 bytes with SHA-256 `125e86f388484993e0ddd18ddd9d6c95f2efa6e7ef2984043b6a1b709b50e0ce`. The AndroidTest APK checksum remains unread because this Work environment's outbound policy blocks the GitHub signed artifact storage host `productionresultssa0.blob.core.windows.net` with HTTP 403. No test APK hash has been inferred.

The current environment also does not permit outbound TLS to `ai-orb-qa-runner.taild037a8.ts.net:8443`, and `QA_RUNNER_TOKEN` is not injected. Do not mark integration or business acceptance passed until the 0.1.3 Runner is deployed with authorized TLS/secret/network access and a real Job receipt plus Evidence ZIP have been read back.

## Next action

After the owner authorizes installation of this exact 0.1.3 candidate to the existing Runner VM and the Work environment receives the narrow artifact-storage/Runner routes plus the Runner token through secret injection, run `python3 scripts/qa_runner/api36_handoff.py`. Keep the V1.4 Goal ACTIVE until runtime and remaining physical-device gates are satisfied.
