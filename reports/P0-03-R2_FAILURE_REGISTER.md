# P0-03 R2 Failure Register

| ID | Gate | Failure | Impact | Action taken | Status |
|---|---|---|---|---|---|
| FR-01 | G01 Artifact download | GitHub returned the expected Artifact metadata, but the binary transfer through the artifact-storage redirect returned HTTP 403 Forbidden. No bytes were downloaded (the attempted output is zero bytes). | ZIP hash, APK size/hash, internal model hashes, and APK manifest could not be verified. The mandatory stop-before-install condition was triggered. | Kept the requested Artifact ID and source commit fixed. Did not retry through another Artifact, rebuild the APK, contact the QA Runner, or mutate the Emulator. Recorded a sanitized failure without the signed download URL. | `GITHUB_ARTIFACT_AUTH_BLOCKED` |

No runtime crash or application behavior was observed. All device and APK execution gates are `NOT_RUN`, not PASS or FAIL.
