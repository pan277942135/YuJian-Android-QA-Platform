# P0-03 R2 — Yujian_App V1.3 Android 16 Install and Launch Acceptance

- **Task ID:** `YUJIAN_QA_RUNNER_P0_03_R2_V13_APK_ANDROID16_E2E`
- **Observed:** 2026-12-03 02:47 UTC
- **Final status:** `GITHUB_ARTIFACT_AUTH_BLOCKED`

## Gate results

| Gate | Result | Evidence |
|---|---|---|
| GitHub Actions run | PASS | Run `46834173082` completed successfully on `main` at commit `22b60d3ea0576427b21758d01ee5722505c59e87`. |
| QA Platform base suite | PASS | `bash scripts/run-tests.sh`: 44 tests passed, plus Python compile, shell syntax, and `security-review.sh`. |
| Artifact identity and metadata | PASS | Artifact `15583215141` has the exact requested name and workflow run; GitHub reports it unexpired through `2026-12-09T07:52:59Z`. |
| Artifact ZIP download | `GITHUB_ARTIFACT_AUTH_BLOCKED` | `gh api` reached the artifact download route, but the redirected binary transfer returned HTTP 403 Forbidden. The expected Artifact ZIP SHA256 could not be checked; the attempted local output is zero bytes. |
| Blocker evidence package | HISTORICAL PASS RECORDED; CURRENT FILE MISSING | The original R2 report records that `artifacts/p0-03/r2/EVIDENCE.zip` passed `unzip -t` and SHA256 checks, but neither that ZIP nor the referenced `SHA256SUMS` is present in this checkout. The historical package result cannot be re-read or independently revalidated here. It was not device runtime evidence. |
| Credential leak scan | PASS | The R1/R2 report, JSON, and provenance files were scanned for credential literals, Bearer values, and signed URL signatures; none were found. |
| APK ZIP integrity, size, SHA256, models, and manifest | NOT RUN | No Artifact ZIP bytes were obtained. |
| QA Runner device preflight | NOT RUN | Stopped at the Artifact gate; no Runner API request was made. |
| APK upload/install, app launch, 60-second observation | NOT RUN | No APK was substituted or rebuilt. No device mutation was made. |
| Screenshot, Logcat, recording, Runner Evidence export | NOT RUN | There was no installed app to observe. |
| Full fish-recognition UI flow | NOT RUN | No UI interaction was attempted. |

The GitHub API metadata and CI result are valid, but they do not prove the Artifact ZIP or APK bytes. Installation was stopped before any Runner or device request, as required by the frozen-artifact gate.

## Frozen APK requirements

The requested Artifact ID, name, workflow run, source commit, expected ZIP/APK sizes, hashes, package identity, Activity, and model hashes are recorded as expected values in [`../artifacts/p0-03/r2/APK_PROVENANCE.json`](../artifacts/p0-03/r2/APK_PROVENANCE.json). APK-internal values remain unverified because the binary was unavailable. No replacement Artifact or locally rebuilt APK was used.

## R1 history protection

The existing local R1 report and Runtime Evidence JSON were present as untracked files on entry and were preserved byte-for-byte. They were not represented as previously committed to `main`. Their entry-time SHA256 values are recorded in the R2 Runtime Evidence JSON. No R1 file was edited.

## Runtime evidence

[`P0-03-R2_RUNTIME_EVIDENCE.json`](P0-03-R2_RUNTIME_EVIDENCE.json) and [`P0-03-R2_FAILURE_REGISTER.md`](P0-03_FAILURE_REGISTER.md) record the metadata result, sanitized HTTP 403 failure, zero-byte transfer result, and all gated checks that were not run. The original report described an R2 pre-install blocker package, but the ZIP and its checksum manifest are absent from this checkout; that historical package cannot be independently re-read here. It was not device runtime evidence and is not an APK installation or launch PASS.

## Scope correction and V1.4 follow-up (2026-12-03)

R2 remains a historical V1.3 artifact-acquisition/pre-install attempt. Its recorded GitHub artifact-storage HTTP 403 is accurate for that run; it is not evidence for the V1.4 candidate and it is not a repeat V1.4 device test. No old R2 APK was reused.

At the earlier V1.4 R1 checkpoint, GitHub API metadata confirmed the exact run, source, artifact name, unexpired status, published ZIP digest `89d7fc45fea21767f484df1b3b67c98fd2ffb37ccf8f7ae475794096fc859b22`, and ZIP size `200666715` bytes. The artifact connector returned a temporary File Service reference, but the Cloud workspace could not materialize it because the signed content host returned proxy HTTP 403. That earlier checkpoint therefore had no local ZIP comparison or AndroidTest APK hash/size. This remains an accurate historical observation for that attempt.

The V1.4 Work client has `--artifact-zip` and `--chunk-manifest` inputs with per-chunk, whole-ZIP, embedded APK checksum, ZIP CRC, and source-SHA validation. The earlier checkpoint had no matching Library files. On 2026-12-03 R1.1, the supplied Sediment manifest, SHA256SUMS, and all 12 Library chunks were read and verified. The reconstructed original ZIP matched the published 200666715-byte size and SHA-256 `89d7fc45fea21767f484df1b3b67c98fd2ffb37ccf8f7ae475794096fc859b22`; `unzip -t` passed. The same ZIP yielded App APK `200151991` bytes / `125e86f388484993e0ddd18ddd9d6c95f2efa6e7ef2984043b6a1b709b50e0ce` and AndroidTest APK `4664613` bytes / `a49bf6f3af3ce2a94ad410da2251b2630d83ab6862c9e0505202f916e1eb5da8`; `model_release_contract.build_sha` matched the locked SHA. No GitHub Blob download or replacement build was used.

R1.1 separately verified the Runner 0.1.3 deployment package, but did not activate it. The selected Cloud Work has no VM management identity, no `QA_RUNNER_TOKEN` binding, and the unauthenticated Runner HTTPS 8443 probe was denied by proxy CONNECT 403 before TLS. No authenticated device discovery, APK upload, or AndroidTest Job was run. The first test Job remains `NOT_CREATED`; result JSON and Evidence ZIP remain unavailable. See `Yujian_App/harness/reports/YUJIAN_26KF_REAL_RECOGNITION_MASK_FISHPATH_RESULT_E2E_P0_V1_4/API36_ARTIFACT_HANDOFF_2026-12-03_R1_1.json` for the chunk, archive, APK, and current preflight evidence.

The unauthenticated health probe was repeated at `2026-12-03T08:32:29Z`; proxy CONNECT still returned 403 before TLS. Tailscale access, the Runner hostname grant, and `QA_RUNNER_TOKEN` binding remain unavailable in this Work.

**Current V1.4 status:** `BLOCKED_RUNNER_ACTIVATION_AND_AUTHENTICATED_DEVICE_PREFLIGHT`. The APK acquisition/verification gate is complete via the supplied Library chunks. R2 remains a separate historical V1.3 pre-install result and is not device acceptance evidence for V1.4.
