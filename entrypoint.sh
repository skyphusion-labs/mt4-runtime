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

if [ "$(id -u)" -eq 0 ]; then
  mkdir -p "$WINEPREFIX" "$HOME/log" /var/run/mt4
  chown -R trader:trader "$WINEPREFIX" "$HOME" /var/run/mt4
  exec runuser --preserve-environment -u trader -- "$0" "$@"
fi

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

# Old behaviour when nothing asks for a desk: the terminal is the process.
if [ -z "${MT4_EXPERT:-}" ] && [ -z "${MT4_LOGIN:-}" ] && [ -z "${STRAIGHTEDGE_CONFIG:-}" ]; then
  exec wine "$terminal"
fi

# /portable keeps the data folder, and so MQL4/Experts, in the install
# folder, where deploy-expert.sh put the compiled Expert.
ini=/var/run/mt4/start.ini
set -- /portable
if [ -n "${MT4_EXPERT:-}" ] || [ -n "${MT4_LOGIN:-}" ]; then
  python3 -m mt4runtime start-ini --out "$ini"
  set -- "$@" "$(winepath -w "$ini")"
fi
unset MT4_PASSWORD

# The terminal gets a clean environment: no desk or chat secrets.
env -i HOME="$HOME" USER="${USER:-trader}" PATH="$PATH" LANG="${LANG:-C.UTF-8}" \
  DISPLAY="$DISPLAY" WINEPREFIX="$WINEPREFIX" WINEDEBUG="$WINEDEBUG" \
  WINEDLLOVERRIDES="$WINEDLLOVERRIDES" \
  wine "$terminal" "$@" >"$HOME/log/terminal.log" 2>&1 &
echo $! >/var/run/mt4/terminal.pid

# The startup file can hold the broker password. The terminal reads it
# at launch, so it does not stay on disk.
(sleep 60; rm -f "$ini") &

desk_pid=""
if [ -n "${STRAIGHTEDGE_CONFIG:-}" ]; then
  /opt/mt4-runtime/scripts/run-desk.sh &
  desk_pid=$!
  echo "$desk_pid" >/var/run/mt4/desk.pid
fi

# Either process ending ends the container, so the restart policy brings
# both back together.
while kill -0 "$(cat /var/run/mt4/terminal.pid)" 2>/dev/null; do
  if [ -n "$desk_pid" ] && ! kill -0 "$desk_pid" 2>/dev/null; then
    echo "desk exited" >&2
    wineserver -k >/dev/null 2>&1 || true
    exit 1
  fi
  sleep 5
done
echo "terminal exited" >&2
if [ -n "$desk_pid" ]; then
  kill "$desk_pid" 2>/dev/null || true
fi
exit 1
