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
| Blocker evidence package | PASS | `artifacts/p0-03/r2/EVIDENCE.zip` contains the provenance, report, failure register, and Runtime Evidence documenting this pre-install stop; `unzip -t` and SHA256 manifest checks passed. It is not device runtime evidence. |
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

[`P0-03-R2_RUNTIME_EVIDENCE.json`](P0-03-R2_RUNTIME_EVIDENCE.json) and [`P0-03-R2_FAILURE_REGISTER.md`](P0-03_FAILURE_REGISTER.md) record the metadata result, sanitized HTTP 403 failure, zero-byte transfer result, and all gated checks that were not run. The R2 `EVIDENCE.zip` is a pre-install blocker-evidence package only; it does not contain device runtime evidence and is not an APK installation or launch PASS.
