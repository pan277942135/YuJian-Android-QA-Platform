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

For the separately locked V1.4 candidate (`3f45dac423947120a12709df9d41a11f01f456fe`, CI run `47026650336`, artifact `15682369566`), GitHub API metadata confirms the exact run, source, artifact name, unexpired status, published ZIP digest `89d7fc45fea21767f484df1b3b67c98fd2ffb37ccf8f7ae475794096fc859b22`, and ZIP size `200666715` bytes. The artifact connector accepted the exact download request and returned a temporary File Service reference, but the Cloud workspace could not materialize it: its signed content host returned proxy HTTP 403. The published ZIP digest and size therefore cannot yet be compared with local bytes, and the AndroidTest APK hash/size remain unverified. A different local build-output APK was found, but its SHA-256 does not match the locked App APK and it was rejected.

The V1.4 Work client now has `--artifact-zip` and `--chunk-manifest` inputs with per-chunk, whole-ZIP, embedded APK checksum, ZIP CRC, and source-SHA validation. No matching local ZIP, Library chunk manifest, or chunk files were available in the checked workspace; no connected ChatGPT Space Library was listed. The fixed UI test was not submitted; Job ID is `NOT_CREATED`, and there is no V1.4 Evidence ZIP. Runner 0.1.3 deployment and authenticated API36 discovery were also not attempted because this Cloud environment exposes no existing VM deployment identity, has no `QA_RUNNER_TOKEN` binding, and cannot reach the Runner host on the approved HTTPS 8443 path. No network policy, firewall, Tailscale ACL, or token was changed.

**Current V1.4 status:** `BLOCKED_BEFORE_APK_VERIFICATION`; required next file entry is either a workspace-readable ZIP for artifact `15682369566` or a local JSON chunk manifest plus all referenced chunks. This status is separate from R2's historical V1.3 result.
