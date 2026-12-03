#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Starts as root so it can hand the prefix volume to the trader user, then
# drops privileges before Wine or cloudflared run.
set -eu

export DISPLAY="${DISPLAY:-:99}"
export WINEPREFIX="${WINEPREFIX:-/home/trader/.mt4}"
export WINEDEBUG="${WINEDEBUG:--all}"
export WINEDLLOVERRIDES="${WINEDLLOVERRIDES:-mscoree,mshtml=}"
export HOME="${HOME:-/home/trader}"

# root-begin
if [ "$(id -u)" -eq 0 ]; then
  mkdir -p "$WINEPREFIX" "$HOME/log" /var/run/mt4
  chown -R trader:trader "$WINEPREFIX" "$HOME" /var/run/mt4
  # --preserve-environment would carry root's USER across; Wine and the
  # Common Files path both have to name trader.
  export USER=trader LOGNAME=trader
  exec runuser --preserve-environment -u trader -- "$0" "$@"
fi
# root-end

mkdir -p "$HOME/log" /var/run/mt4

Xvfb "$DISPLAY" -screen 0 1280x800x24 -nolisten tcp >"$HOME/log/xvfb.log" 2>&1 &
echo $! >/var/run/mt4/xvfb.pid

ready=0
i=0
while [ "$i" -lt 50 ]; do
  if xdpyinfo -display "$DISPLAY" >/dev/null 2>&1; then
    ready=1
    break
  fi
  i=$((i + 1))
  sleep 0.1
done
if [ "$ready" -ne 1 ]; then
  echo "display $DISPLAY did not come up" >&2
  exit 1
fi

# Wine dialogs do not take clicks on a bare Xvfb. A window manager has to
# own the display first.
openbox >"$HOME/log/openbox.log" 2>&1 &
echo $! >/var/run/mt4/openbox.pid

if [ -n "${CLOUDFLARE_TUNNEL_TOKEN:-}" ]; then
  : >/var/run/mt4/tunnel.requested
  # The token is passed only in the child environment, then dropped here.
  TUNNEL_TOKEN="$CLOUDFLARE_TUNNEL_TOKEN" \
    cloudflared tunnel --no-autoupdate run >"$HOME/log/cloudflared.log" 2>&1 &
  echo $! >/var/run/mt4/cloudflared.pid
  unset CLOUDFLARE_TUNNEL_TOKEN
  unset TUNNEL_TOKEN
fi

if [ "${MT4_INSTALL:-1}" != "0" ]; then
  /opt/mt4-runtime/scripts/install-mt4.sh
fi

if [ "${MT4_INSTALL_ONLY:-0}" = "1" ]; then
  exit 0
fi

if [ "${MT4_REQUIRE_TERMINAL:-1}" = "0" ]; then
  while kill -0 "$(cat /var/run/mt4/xvfb.pid)" 2>/dev/null; do
    sleep 30
  done
  exit 1
fi

terminal=$(python3 -m mt4runtime find-terminal --prefix "$WINEPREFIX" || true)
if [ -z "$terminal" ]; then
  echo "terminal.exe is not installed" >&2
  exit 1
fi
printf '%s\n' "$terminal" >/var/run/mt4/terminal.path

if [ -n "${MT4_EXPERT_SOURCE:-}" ]; then
  /opt/mt4-runtime/scripts/deploy-expert.sh "$MT4_EXPERT_SOURCE" >/dev/null
  MT4_EXPERT="${MT4_EXPERT:-$(basename "$MT4_EXPERT_SOURCE" .mq4)}"
  export MT4_EXPERT
fi

# checks-begin
# Everything that can be refused is refused before the terminal starts.
if [ "${MT4_EXPERT_TRADES:-0}" = "1" ] && [ -z "${MT4_EXPERT:-}" ]; then
  echo "MT4_EXPERT_TRADES=1 needs an Expert (MT4_EXPERT or MT4_EXPERT_SOURCE)" >&2
  exit 2
fi
ttl="${MT4_STARTUP_FILE_TTL:-60}"
case "$ttl" in
  '' | *[!0-9]*)
    echo "MT4_STARTUP_FILE_TTL must be a whole number of seconds" >&2
    exit 2
    ;;
esac
# The length check first: a 20-digit value is out of range for -gt.
if [ "${#ttl}" -gt 4 ] || [ "$ttl" -lt 10 ] || [ "$ttl" -gt 3600 ]; then
  echo "MT4_STARTUP_FILE_TTL must be 10 to 3600 seconds" >&2
  exit 2
fi
if [ -n "${MT4_SIDECAR:-}" ] && { [ ! -f "$MT4_SIDECAR" ] || [ ! -x "$MT4_SIDECAR" ]; }; then
  echo "MT4_SIDECAR $MT4_SIDECAR is not an executable file" >&2
  exit 2
fi
# checks-end

# Unchanged when no hook is asked for: the terminal is the process.
if [ -z "${MT4_EXPERT:-}" ] && [ -z "${MT4_LOGIN:-}" ] && [ -z "${MT4_SIDECAR:-}" ]; then
  exec wine "$terminal"
fi

# The startup file can hold the broker password. /dev/shm is a tmpfs, so
# the file never reaches the writable layer and is gone when the container
# stops, however it stops. The trap also removes it on a normal exit. It
# is private to this container unless the IPC namespace is shared
# (--ipc=host or --ipc=container:).
ini=/dev/shm/mt4-start.ini
sidecar_pid=""
# stop-begin
# docker stop signals only this shell (tini forwards to it), and once this
# shell exits everything left is SIGKILLed. So pass the stop on and wait:
# TERM the sidecar, end the Wine session so the terminal gets its shutdown
# messages and can save, give the sidecar a bounded time to finish, then
# take the wineserver down. All of it fits Docker's 10 s default.
stop() {
  rm -f "$ini"
  if [ -n "$sidecar_pid" ]; then
    kill -TERM "$sidecar_pid" 2>/dev/null || true
  fi
  timeout 5 wineboot --end-session >/dev/null 2>&1 || true
  waited=0
  while [ -n "$sidecar_pid" ] && kill -0 "$sidecar_pid" 2>/dev/null \
    && [ "$waited" -lt "${MT4_SIDECAR_STOP_WAIT:-3}" ]; do
    sleep 1
    waited=$((waited + 1))
  done
  wineserver -k >/dev/null 2>&1 || true
}
trap 'rm -f "$ini"' EXIT
trap 'stop; exit 143' TERM INT
# stop-end

# /portable keeps the data folder, and so MQL4/Experts, in the install
# folder, where deploy-expert.sh put the compiled Expert.
# A startup file on every hook start, even with no Expert and no login:
# it states the Experts switches, so an earlier start's profile cannot
# leave Expert trading on.
# ini-begin
python3 -m mt4runtime start-ini --out "$ini"
# Assigned first: a failed substitution inside `set --` would not stop
# the script, and the terminal would start without the file.
win_ini=$(winepath -w "$ini")
if [ -z "$win_ini" ]; then
  echo "winepath gave no path for the startup file" >&2
  exit 1
fi
# ini-end
unset MT4_PASSWORD
set -- /portable "$win_ini"

wine "$terminal" "$@" >"$HOME/log/terminal.log" 2>&1 &
terminal_pid=$!
echo "$terminal_pid" >/var/run/mt4/terminal.pid

# The terminal reads the startup file at launch. A slow first start may
# need longer; MT4_STARTUP_FILE_TTL sets the seconds (checked above).
(sleep "$ttl"; rm -f "$ini") &

# One optional process next to the terminal, as the same user. It shares
# the terminal's uid, so it can read anything the terminal can, including
# the broker password in the startup file or a password file, and the
# account the terminal may save in the prefix. That is a limit of this
# hook, not a boundary.
if [ -n "${MT4_SIDECAR:-}" ]; then
  MT4_COMMON_FILES=$(python3 -m mt4runtime common-files --prefix "$WINEPREFIX" --user "$(id -un)")
  mkdir -p "$MT4_COMMON_FILES"
  export MT4_COMMON_FILES
  "$MT4_SIDECAR" &
  sidecar_pid=$!
  echo "$sidecar_pid" >/var/run/mt4/sidecar.pid
fi

# Either process ending ends the container, so the restart policy brings
# both back together.
while kill -0 "$terminal_pid" 2>/dev/null; do
  if [ -n "$sidecar_pid" ] && ! kill -0 "$sidecar_pid" 2>/dev/null; then
    echo "sidecar exited" >&2
    wineserver -k >/dev/null 2>&1 || true
    exit 1
  fi
  # In the background, so a stop signal runs the trap at once rather than
  # after the sleep.
  sleep 5 &
  wait $! || true
done
echo "terminal exited" >&2
# Same bounded TERM-and-wait for the sidecar as on docker stop.
stop
exit 1
