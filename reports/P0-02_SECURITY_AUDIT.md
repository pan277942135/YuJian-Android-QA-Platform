# P0-02 Security Audit

**Result: pre-deployment security boundary preserved; live service security checks blocked.**

## Source and package

- Deployment source is pinned to `9899acddd8c34161548cb0ce221ae0ecf7a2dac5`, matching GitHub `main` at the source-lock check.
- `dist/qa-runner-0.1.0.tar.gz` matches SHA-256 `73add1c2326054bced9c776510280abad4290fca38543388295621fe294019eb`.
- Archive inventory contains 42 entries. The phase-one package audit and report state that no token literal, private TLS key, Python cache or VM data is included.
- Per-file SHA-256 records are stored in `artifacts/p0-02/deployment-files.sha256`.

## Access and change review

- Cloud environment status reports the VPN configured, no enrollment failure, and automatic Tailscale access enabled. The proxy status reports Tailscale `Running`.
- Probes were limited to the intended Tailscale destination and TCP ports 8443 and 22. No public SSH/8443 probe was made.
- TCP 8443 returned an upstream proxy 503. TCP 22 timed out. No SSH credential was supplied and no authentication attempt was made.
- No GCP VM command, systemd operation, firewall change, Tailscale ACL change, token generation, certificate issuance or service installation occurred.
- No Bearer token, private key, certificate private material or credential value is present in this report or the runtime evidence.

## Live controls not verified

TLS chain/hostname validation against the Runner, Bearer authentication, API authorization, systemd hardening at runtime, log privacy, Android/ADB access and Evidence generation were not reached. The proxy's 503 is not evidence about the Runner's TLS or application behavior. These controls remain unverified until a legitimate VM access path and a reachable service exist.

## Required before deployment resumes

Confirm the target node's online/tag state and provide a narrowly scoped Tailscale TCP 22 path for `tag:codex` to `tag:qa-runner` only if permitted by the operator. Provide an approved short-lived VM login through GCP OS Login or an equivalent managed mechanism. Keep public SSH closed and leave GCP firewall and Tailscale ACL unchanged until separately authorized.

**Security disposition:** no unauthorized infrastructure changes; no secrets disclosed; deployment access remains blocked.
