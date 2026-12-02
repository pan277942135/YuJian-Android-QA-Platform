#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

TLS_HOST="ai-orb-qa-runner.taild037a8.ts.net"
TLS_ROOT="/etc/qa-runner/tls"
TLS_RELEASES="$TLS_ROOT/releases"
TLS_CURRENT="$TLS_ROOT/current"
RENEW_BEFORE_SECONDS=2592000
SERVICE="qa-runner.service"

if [[ ${EUID} -ne 0 ]]; then
  echo "Run as root." >&2
  exit 1
fi
command -v tailscale >/dev/null || { echo "tailscale CLI is required." >&2; exit 1; }
command -v openssl >/dev/null || { echo "openssl is required." >&2; exit 1; }
getent group qa-runner >/dev/null || { echo "qa-runner group is missing; run install-gcp-runner.sh first." >&2; exit 1; }

ensure_tls_dir() {
  local path="$1"
  if [[ -e "$path" ]]; then
    [[ -d "$path" && ! -L "$path" ]] || { echo "$path is not a real directory." >&2; exit 1; }
    [[ "$(stat -c '%U:%G:%a' "$path")" == "root:qa-runner:750" ]] || { echo "$path has unexpected ownership or permissions." >&2; exit 1; }
  else
    install -d -o root -g qa-runner -m 0750 "$path"
  fi
}
ensure_tls_dir "$TLS_ROOT"
ensure_tls_dir "$TLS_RELEASES"
if [[ -e "$TLS_CURRENT" && ! -L "$TLS_CURRENT" ]]; then
  echo "$TLS_CURRENT exists and is not a symlink; refusing to replace it." >&2
  exit 1
fi
if [[ -L "$TLS_CURRENT" ]]; then
  CURRENT_TARGET="$(readlink -f "$TLS_CURRENT" || true)"
  [[ "$CURRENT_TARGET" == "$TLS_RELEASES/"* ]] || { echo "$TLS_CURRENT points outside the managed release directory." >&2; exit 1; }
fi
exec 9>"$TLS_ROOT/.refresh.lock"
flock -n 9 || exit 0

if [[ -f "$TLS_CURRENT/tls.crt" && -f "$TLS_CURRENT/tls.key" ]]; then
  CURRENT_CERT_HASH="$(openssl x509 -in "$TLS_CURRENT/tls.crt" -pubkey -noout 2>/dev/null | openssl pkey -pubin -outform DER 2>/dev/null | sha256sum | awk '{print $1}' || true)"
  CURRENT_KEY_HASH="$(openssl pkey -in "$TLS_CURRENT/tls.key" -pubout -outform DER 2>/dev/null | sha256sum | awk '{print $1}' || true)"
  if [[ -n "$CURRENT_CERT_HASH" && "$CURRENT_CERT_HASH" == "$CURRENT_KEY_HASH" ]] \
    && openssl x509 -in "$TLS_CURRENT/tls.crt" -noout -checkhost "$TLS_HOST" >/dev/null 2>&1 \
    && openssl x509 -in "$TLS_CURRENT/tls.crt" -noout -checkend "$RENEW_BEFORE_SECONDS" >/dev/null 2>&1; then
    exit 0
  fi
fi

CURRENT_IPS="$(tailscale ip -4 2>/dev/null || true)"
if ! grep -Fxq "100.67.72.66" <<<"$CURRENT_IPS"; then
  echo "Expected Tailscale address 100.67.72.66 is not assigned; certificate refresh stopped." >&2
  exit 1
fi

STAGING="$(mktemp -d "$TLS_RELEASES/.staging.XXXXXX")"
cleanup() { [[ -z "$STAGING" ]] || rm -rf -- "$STAGING"; }
trap cleanup EXIT

tailscale cert --cert-file="$STAGING/tls.crt" --key-file="$STAGING/tls.key" "$TLS_HOST"
openssl x509 -in "$STAGING/tls.crt" -noout -checkhost "$TLS_HOST" >/dev/null
openssl x509 -in "$STAGING/tls.crt" -noout -checkend "$RENEW_BEFORE_SECONDS" >/dev/null
CERT_KEY_HASH="$(openssl x509 -in "$STAGING/tls.crt" -pubkey -noout | openssl pkey -pubin -outform DER 2>/dev/null | sha256sum | awk '{print $1}')"
PRIVATE_KEY_HASH="$(openssl pkey -in "$STAGING/tls.key" -pubout -outform DER 2>/dev/null | sha256sum | awk '{print $1}')"
if [[ -z "$CERT_KEY_HASH" || "$CERT_KEY_HASH" != "$PRIVATE_KEY_HASH" ]]; then
  echo "Tailscale returned a certificate and key that do not match." >&2
  exit 1
fi

chown root:qa-runner "$STAGING/tls.crt" "$STAGING/tls.key"
chmod 0640 "$STAGING/tls.crt" "$STAGING/tls.key"
chown root:qa-runner "$STAGING"
chmod 0750 "$STAGING"
RELEASE_ID="$(date -u +%Y%m%dT%H%M%SZ)-$(openssl rand -hex 3)"
RELEASE_DIR="$TLS_RELEASES/$RELEASE_ID"
mv -- "$STAGING" "$RELEASE_DIR"
STAGING=""
PREVIOUS_TARGET=""
if [[ -L "$TLS_CURRENT" ]]; then
  PREVIOUS_TARGET="$(readlink "$TLS_CURRENT")"
fi

NEXT_LINK="$TLS_ROOT/.current.$$"
ln -s "releases/$RELEASE_ID" "$NEXT_LINK"
mv -Tf -- "$NEXT_LINK" "$TLS_CURRENT"

if systemctl is-active --quiet "$SERVICE"; then
  if ! systemctl restart "$SERVICE"; then
    if [[ -n "$PREVIOUS_TARGET" ]]; then
      RESTORE_LINK="$TLS_ROOT/.restore.$$"
      ln -s "$PREVIOUS_TARGET" "$RESTORE_LINK"
      mv -Tf -- "$RESTORE_LINK" "$TLS_CURRENT"
      systemctl restart "$SERVICE" || true
    else
      rm -f -- "$TLS_CURRENT"
    fi
    echo "QA Runner did not restart with the new certificate; restored the previous certificate link." >&2
    exit 1
  fi
fi

trap - EXIT
echo "Tailscale HTTPS certificate refreshed for $TLS_HOST."
