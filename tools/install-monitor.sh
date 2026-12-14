#!/bin/bash
# Keep the priority monitor running for this macOS account. Preview is the default.
#   tools/install-monitor.sh print|install|status|uninstall [--live]
set -euo pipefail

action="${1:-}"
mode="${2:-}"
root="$(cd "$(dirname "$0")/.." && pwd -P)"
label="${ROLETRAIL_LABEL:-com.roletrail.monitor}"
agents="$HOME/Library/LaunchAgents"
plist="$agents/$label.plist"
logs="$HOME/Library/Logs/RoleTrail"
python="$root/.venv/bin/python"
domain="gui/$(id -u)"
wait_seconds="${ROLETRAIL_WAIT:-60}"

usage() {
  echo "Use: $0 print|install|status|uninstall [--live]" >&2
  exit 2
}

[[ "$label" =~ ^[A-Za-z0-9.-]+$ ]] || { echo "Invalid label." >&2; exit 2; }
[[ "$wait_seconds" =~ ^[0-9]{1,3}$ ]] || { echo "Invalid wait." >&2; exit 2; }
[[ $# -le 2 && ( -z "$mode" || "$mode" == "--live" ) ]] || usage

render() {
  ROOT="$root" LABEL="$label" LOG="$logs/$label.log" MODE="$mode" "$python" - <<'PY'
import os
import plistlib
import sys

root = os.environ["ROOT"]
command = [root + "/.venv/bin/python", "-m", "jobfinder.monitor", "run"]
if os.environ["MODE"] != "--live":
    command.append("--preview")
plistlib.dump({
    "Label": os.environ["LABEL"],
    "ProgramArguments": command,
    "WorkingDirectory": root,
    "EnvironmentVariables": {"PYTHONUNBUFFERED": "1", "PYTHONDONTWRITEBYTECODE": "1"},
    "RunAtLoad": True,
    "KeepAlive": {"SuccessfulExit": False},
    "ThrottleInterval": 60,
    "ExitTimeOut": 90,
    "ProcessType": "Background",
    "Umask": 0o077,
    "StandardOutPath": os.environ["LOG"],
    "StandardErrorPath": os.environ["LOG"],
}, sys.stdout.buffer)
PY
}

healthy() { (cd "$root" && "$python" -m jobfinder.monitor health); }

# macOS asks before a background service may read these folders. Until someone
# answers, the service hangs with an empty log.
protected() {
  case "$root/" in
    "$HOME/Documents/"*|"$HOME/Desktop/"*|"$HOME/Downloads/"*|"$HOME/Library/Mobile Documents/"*) ;;
    *) return 1 ;;
  esac
}

loaded() { launchctl print "$domain/$label" >/dev/null 2>&1; }

stop() {
  loaded || return 0
  launchctl bootout "$domain/$label" 2>/dev/null || true
  for _ in $(seq 1 100); do
    loaded || return 0
    sleep 1
  done
  echo "The monitor did not stop. Nothing was changed." >&2
  return 1
}

case "$action" in
  print|install)
    [[ -x "$python" ]] || { echo "Create .venv and install requirements.txt first." >&2; exit 1; }
    ;;
  status|uninstall) [[ -z "$mode" ]] || usage ;;
  *) usage ;;
esac

if [[ "$action" != "print" && "$(uname -s)" != "Darwin" ]]; then
  echo "This installer is for macOS. See docs/monitor-no-docker.md for Linux and Windows." >&2
  exit 1
fi

case "$action" in
  print) render ;;
  install)
    check=(check)
    [[ "$mode" == "--live" ]] || check+=(--preview)
    (cd "$root" && "$python" -m jobfinder.monitor "${check[@]}")
    if protected; then
      echo "This checkout is in a folder that macOS protects. If macOS asks, click Allow."
      echo "To avoid the question, keep the checkout in a folder such as ~/RoleTrail."
    fi
    stop
    umask 077
    mkdir -p "$agents" "$logs"
    render > "$plist.tmp"
    plutil -lint -s "$plist.tmp"
    mv "$plist.tmp" "$plist"
    launchctl bootstrap "$domain" "$plist"
    for ((i = 0; i < wait_seconds; i++)); do
      healthy && break
      sleep 1
    done
    if ! healthy; then
      stop
      rm -f "$plist"
      echo "The monitor did not start within $wait_seconds seconds, so $label was removed." >&2
      protected && echo "Likely cause: macOS blocked access to this folder." >&2
      echo "Log: $logs/$label.log" >&2
      exit 1
    fi
    echo "Installed $label and confirmed its heartbeat. It starts at sign-in and checks only while this Mac is awake."
    echo "Log: $logs/$label.log"
    ;;
  status)
    if loaded; then
      launchctl print "$domain/$label" | grep -E '^[[:space:]]+(state|pid|runs|last exit code) ='
    else
      echo "$label is not installed."
    fi
    healthy && echo "Heartbeat: current" \
      || echo "Heartbeat: none or stale"
    ;;
  uninstall)
    stop
    rm -f "$plist"
    echo "Removed $label. Job history, settings and logs are kept."
    ;;
esac
