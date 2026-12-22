#!/bin/sh
# Installs qbot as the per-user launchd agent local.qbot: it starts at login and again whenever it
# exits. `make install-service` runs this; the Owner runs that by hand.
#
#   scripts/install-service.sh [--dry-run] [--no-build]
#
#   --dry-run    print what would happen and the plist; change nothing
#   --no-build   skip installing dependencies and building the UI
#
# Running it again reinstalls: the running agent is stopped and the new one loaded.
# QBOT_LAUNCHCTL replaces launchctl (tests use a fake).
set -eu

usage() { sed -n '2,11s/^# \{0,1\}//p' "$0"; }
die() { echo "install-service: $*" >&2; exit 1; }

dry_run=0
build=1
for arg in "$@"; do
  case $arg in
    --dry-run) dry_run=1 ;;
    --no-build) build=0 ;;
    -h | --help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
  esac
done

[ "$(uname -s)" = Darwin ] || die "launchd agents are macOS only"

repo=$(cd "$(dirname "$0")/.." && pwd)
label=local.qbot
launchctl=${QBOT_LAUNCHCTL:-launchctl}
domain="gui/$(id -u)"
agents_dir="$HOME/Library/LaunchAgents"
plist="$agents_dir/$label.plist"
log_dir="$HOME/Library/Logs/qbot"
log_file="$log_dir/service.log"

# launchd starts jobs with a bare PATH: carry over where this shell finds qbot's tools.
service_path=""
add_path() {
  case ":$service_path:" in
    *":$1:"*) ;;
    *) service_path=${service_path:+$service_path:}$1 ;;
  esac
}
for tool in uv docker; do
  found=$(command -v "$tool" 2>/dev/null) && add_path "$(dirname "$found")"
done
for dir in /opt/homebrew/bin /usr/local/bin /usr/bin /bin /usr/sbin /sbin; do add_path "$dir"; done

if [ "$build" = 1 ]; then
  if [ "$dry_run" = 1 ]; then
    echo "Would install dependencies and build the UI: make -C $repo deps web"
  else
    echo "Installing dependencies and building the UI..."
    make -C "$repo" deps web
  fi
fi

[ -x "$repo/.venv/bin/python" ] || die "no virtualenv at $repo/.venv: run make deps"
plist_xml=$("$repo/.venv/bin/python" -m qbot.service plist \
  --repo "$repo" --path "$service_path" --log-file "$log_file")

if [ "$dry_run" = 1 ]; then
  echo "Would write $plist:"
  echo "$plist_xml"
  echo "Would load it: $launchctl bootstrap $domain $plist"
  exit 0
fi

mkdir -p "$agents_dir" "$log_dir"
printf '%s\n' "$plist_xml" >"$plist"
plutil -lint -s "$plist" || die "the plist is invalid: $plist"

if "$launchctl" print "$domain/$label" >/dev/null 2>&1; then
  echo "Stopping the running agent..."
  "$launchctl" bootout "$domain/$label" || true
  tries=0
  while "$launchctl" print "$domain/$label" >/dev/null 2>&1 && [ "$tries" -lt 10 ]; do
    sleep 1
    tries=$((tries + 1))
  done
fi
"$launchctl" bootstrap "$domain" "$plist"

cat <<MSG
Installed $label. It is starting now, and starts at every login. While it runs, the Mac stays
awake on power (the display still turns off).
  Open:     http://localhost:3100
  Logs:     $log_file
  Restart:  make restart
MSG
