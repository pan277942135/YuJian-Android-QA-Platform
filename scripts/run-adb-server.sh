#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

ADB_BIN="${QA_RUNNER_ADB:-}"
[[ "$ADB_BIN" == /* && -x "$ADB_BIN" ]] || { echo "QA_RUNNER_ADB must name an absolute executable." >&2; exit 78; }
[[ -x /usr/bin/ss ]] || { echo "ss is required to verify loopback ADB binding." >&2; exit 78; }
ADB_REAL="$(readlink -f -- "$ADB_BIN")"
LISTENERS="$(/usr/bin/ss -ltnpH '( sport = :5037 )')"
if [[ -n "$LISTENERS" ]]; then
  EXISTING_PID=""
  HAS_IPV4_LOOPBACK=0
  while read -r state recv_q send_q local_addr peer_addr process_info; do
    case "$local_addr" in
      127.0.0.1:5037) HAS_IPV4_LOOPBACK=1 ;;
      '[::1]:5037') ;;
      *) echo "ADB port 5037 is already bound outside loopback ($local_addr); refusing to change it." >&2; exit 78 ;;
    esac
    pid_match="$(sed -n 's/.*pid=\([0-9][0-9]*\).*/\1/p' <<<"$process_info")"
    [[ -n "$pid_match" && -r "/proc/$pid_match/exe" ]] || { echo "ADB port 5037 is occupied by an unverified process; refusing to adopt it." >&2; exit 78; }
    owner="$(stat -c '%U' "/proc/$pid_match")"
    executable="$(readlink -f -- "/proc/$pid_match/exe")"
    [[ "$owner" == "$(id -un)" && "$executable" == "$ADB_REAL" ]] || { echo "ADB port 5037 is not owned by the configured emulator user and SDK binary; refusing to adopt it." >&2; exit 78; }
    [[ -z "$EXISTING_PID" || "$EXISTING_PID" == "$pid_match" ]] || { echo "Multiple processes own ADB port 5037; refusing to adopt them." >&2; exit 78; }
    EXISTING_PID="$pid_match"
  done <<<"$LISTENERS"
  [[ $HAS_IPV4_LOOPBACK -eq 1 ]] || { echo "Existing ADB server has no IPv4 loopback listener; refusing to adopt it." >&2; exit 78; }
  echo "Adopting existing loopback ADB server pid=$EXISTING_PID; it will not be killed by this unit." >&2
  trap 'exit 0' TERM INT
  while kill -0 "$EXISTING_PID" 2>/dev/null; do
    sleep 2
  done
  exit 1
fi

export ADB_SERVER_SOCKET="tcp:127.0.0.1:5037"
exec "$ADB_BIN" -L tcp:127.0.0.1:5037 nodaemon server
