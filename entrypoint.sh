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

# vnc-check-begin
# Checked before anything starts, so a typo does not leave a viewer off
# that someone expected to use.
case "${MT4_VNC:-off}" in
  off | control | view | both) ;;
  *)
    echo "MT4_VNC must be off, control, view or both" >&2
    exit 2
    ;;
esac
# websockify does not check Origin, so without an Origin check any page
# the viewer's browser opens could drive the socket with the Access cookie. Each viewer has its own list, so the
# control socket never accepts the view page's origin: the two hostnames
# are same-site, so SameSite cannot keep them apart.
# MT4_VNC_ORIGIN_CONTROL and MT4_VNC_ORIGIN_VIEW are the allowed origins,
# separated by spaces, each exactly as a browser sends it: https://host
# with a lowercase host, or https://host:port with a port of 1 to 65535,
# no leading zero, and not 443 (a browser leaves the default port out, and
# ExpectOrigin compares the whole string).
if [ -n "${MT4_VNC_ORIGIN:-}" ]; then
  echo "MT4_VNC_ORIGIN is replaced by MT4_VNC_ORIGIN_CONTROL and MT4_VNC_ORIGIN_VIEW" >&2
  exit 2
fi
check_origins() {
  # Counted in the loop, which splits on any blank, so a value of only
  # tabs or newlines is refused as empty too.
  count=0
  set -f
  for origin in $2; do
    count=$((count + 1))
    host=""
    port=""
    case "$origin" in
      https://*) host=${origin#https://} ;;
    esac
    case "$host" in
      *:*)
        port=${host#*:}
        host=${host%%:*}
        ;;
    esac
    bad=0
    case "$host" in
      '' | .* | *. | *..* | -* | *[!a-z0-9.-]*) bad=1 ;;
    esac
    case "$origin" in
      *:) bad=1 ;;
    esac
    if [ -n "$port" ]; then
      case "$port" in
        0* | *[!0-9]*) bad=1 ;;
        *)
          if [ "${#port}" -gt 5 ] || [ "$port" -gt 65535 ] || [ "$port" -eq 443 ]; then
            bad=1
          fi
          ;;
      esac
    fi
    if [ "$bad" -ne 0 ]; then
      echo "$1 $origin is not https://host or https://host:port as a browser sends it (lowercase host, port 1 to 65535, not 443)" >&2
      exit 2
    fi
  done
  set +f
  if [ "$count" -eq 0 ]; then
    echo "MT4_VNC=${MT4_VNC} needs $1, the https origin of that viewer's page" >&2
    exit 2
  fi
}
case "${MT4_VNC:-off}" in
  control) check_origins MT4_VNC_ORIGIN_CONTROL "${MT4_VNC_ORIGIN_CONTROL:-}" ;;
  view) check_origins MT4_VNC_ORIGIN_VIEW "${MT4_VNC_ORIGIN_VIEW:-}" ;;
  both)
    check_origins MT4_VNC_ORIGIN_CONTROL "${MT4_VNC_ORIGIN_CONTROL:-}"
    check_origins MT4_VNC_ORIGIN_VIEW "${MT4_VNC_ORIGIN_VIEW:-}"
    ;;
esac
# vnc-check-end

# xlock-begin
# A restart keeps the container's writable layer, so the lock and socket
# of the last Xvfb are still there, and Xvfb treats a lock as live when
# the pid in it exists. In a new pid namespace that low pid can belong to
# any other process, so Xvfb refuses to start. Remove the pair unless the
# pid in the lock is a running Xvfb. MT4_XTMP is the folder that holds
# them (/tmp); it is only set by the tests.
xtmp="${MT4_XTMP:-/tmp}"
xnum="${DISPLAY#:}"
xnum="${xnum%%.*}"
xlock="$xtmp/.X${xnum}-lock"
xlive=0
if [ -f "$xlock" ]; then
  xpid=$(tr -d ' \t\r\n' <"$xlock" 2>/dev/null || true)
  case "$xpid" in
    '' | *[!0-9]*) ;;
    *)
      xcomm=$(ps -p "$xpid" -o comm= 2>/dev/null || true)
      if [ "${xcomm##*/}" = "Xvfb" ]; then
        xlive=1
      fi
      ;;
  esac
fi
if [ "$xlive" -eq 0 ]; then
  rm -f "$xlock" "$xtmp/.X11-unix/X${xnum}"
fi
# xlock-end

# xauth-begin
# The display takes a cookie, so a connection needs the cookie file. A new
# cookie on every start, in a file only trader can read. The cookie goes in
# on stdin, not on a command line other users could list. XAUTHORITY is
# exported, so the window manager, Wine, x11vnc and any sidecar find it.
XAUTHORITY="${MT4_XAUTHORITY:-$HOME/.Xauthority}"
export XAUTHORITY
rm -f "$XAUTHORITY" "$XAUTHORITY-c" "$XAUTHORITY-l"
(umask 077 && : >"$XAUTHORITY")
printf 'add %s . %s\n' "$DISPLAY" "$(head -c 16 /dev/urandom | od -An -tx1 | tr -d ' \n')" |
  xauth -q -f "$XAUTHORITY" source -
chmod 0600 "$XAUTHORITY"
# A cookie file with no entry would let local clients in without one, so
# the start stops unless the file holds exactly one.
if [ "$(xauth -f "$XAUTHORITY" list 2>/dev/null | grep -c .)" -ne 1 ]; then
  echo "the display cookie file has no entry; not starting an open display" >&2
  exit 1
fi
# xauth-end

Xvfb "$DISPLAY" -screen 0 1280x800x24 -nolisten tcp -auth "$XAUTHORITY" >"$HOME/log/xvfb.log" 2>&1 &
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

# vnc-begin
# A browser view of the display. x11vnc listens on a unix socket in a
# folder only trader can enter (0700), with TCP off on IPv4 and IPv6
# (-rfbport 0 -rfbportv6 -1 -noipv6), and asks
# for a password.
# websockify listens on loopback and passes each connection to that
# socket. The folder also holds one password file per viewer, 0600, new on
# every start of the container and never written to a log. The viewer page
# asks for it. The Origin check and the tunnel route (Cloudflare Access)
# are the outer gates. Each viewer runs in a loop, so a crash brings it
# back and never takes the terminal down with it. control: web 6080.
# view (x11vnc -viewonly -nosel: no input, no clipboard): web 6081.
# The loop writes the x11vnc and websockify pids to vnc-<name>.pid on
# every start, so the healthcheck sees the viewer, not the loop. A viewer
# that keeps failing backs off from 2 to 60 seconds, and a log over 1 MB
# is emptied before the next start.
rm -f /var/run/mt4/vnc-*.pid
vncdir=/var/run/mt4/vnc
# A folder left by an earlier start goes in every mode.
rm -rf "$vncdir"
if [ "${MT4_VNC:-off}" != "off" ]; then
  (umask 077 && mkdir "$vncdir")
  chmod 0700 "$vncdir"
fi
# The viewer password: 8 letters and digits, the most the VNC password
# scheme uses. Written with mode 0600 from the start.
vnc_password() {
  (umask 077 && LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c 8 >"$1")
  chmod 0600 "$1"
}
vnc_log_cap() {
  if [ -f "$1" ] && [ "$(wc -c <"$1")" -gt 1048576 ]; then
    : >"$1"
  fi
}
start_vnc() {
  (
    delay=2
    while :; do
      vnc_log_cap "$HOME/log/x11vnc-$1.log"
      vnc_log_cap "$HOME/log/novnc-$1.log"
      vnc_log_cap "$HOME/log/vnc.log"
      rm -f "$vncdir/$1.sock"
      # $3 is a constant, empty or "-viewonly -nosel", and must split.
      # shellcheck disable=SC2086
      x11vnc -display "$DISPLAY" -auth "$XAUTHORITY" -unixsock "$vncdir/$1.sock" \
        -rfbport 0 -rfbportv6 -1 -noipv6 \
        -passwdfile "$vncdir/$1.password" -shared -forever \
        -quiet $3 >>"$HOME/log/x11vnc-$1.log" 2>&1 &
      vnc=$!
      websockify --web /opt/novnc \
        --auth-plugin ExpectOrigin --auth-source "$4" \
        --unix-target "$vncdir/$1.sock" \
        "127.0.0.1:$2" >>"$HOME/log/novnc-$1.log" 2>&1 &
      web=$!
      echo "$vnc $web" >"/var/run/mt4/vnc-$1.pid"
      started=$(date +%s)
      # Whichever ends first, restart the pair.
      while kill -0 "$vnc" 2>/dev/null && kill -0 "$web" 2>/dev/null; do
        sleep 2
      done
      kill "$vnc" "$web" 2>/dev/null || true
      wait "$vnc" "$web" 2>/dev/null || true
      # A pair that ran a minute was healthy: start the back-off again.
      if [ $(($(date +%s) - started)) -ge 60 ]; then
        delay=2
      fi
      echo "viewer $1 restarting in ${delay}s" >>"$HOME/log/vnc.log"
      sleep "$delay"
      delay=$((delay * 2))
      if [ "$delay" -gt 60 ]; then
        delay=60
      fi
    done
  ) &
}
case "${MT4_VNC:-off}" in
  control)
    vnc_password "$vncdir/control.password"
    start_vnc control 6080 "" "$MT4_VNC_ORIGIN_CONTROL"
    ;;
  view)
    vnc_password "$vncdir/view.password"
    start_vnc view 6081 "-viewonly -nosel" "$MT4_VNC_ORIGIN_VIEW"
    ;;
  both)
    vnc_password "$vncdir/control.password"
    vnc_password "$vncdir/view.password"
    start_vnc control 6080 "" "$MT4_VNC_ORIGIN_CONTROL"
    start_vnc view 6081 "-viewonly -nosel" "$MT4_VNC_ORIGIN_VIEW"
    ;;
esac
# vnc-end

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
# MT4_SIDECAR is one path or several joined by ':'. Every one must be an
# executable file; an empty entry (a doubled or leading ':') is refused.
if [ -n "${MT4_SIDECAR:-}" ]; then
  case "$MT4_SIDECAR" in
    :* | *::* | *:)
      echo "MT4_SIDECAR has an empty entry" >&2
      exit 2
      ;;
  esac
  set -f
  old_ifs=$IFS
  IFS=:
  for sidecar in $MT4_SIDECAR; do
    # A bare name is checked here as a file in this folder but run from
    # PATH, so the two could differ. Only absolute paths.
    case "$sidecar" in
      /*) ;;
      *)
        echo "MT4_SIDECAR $sidecar is not an absolute path" >&2
        exit 2
        ;;
    esac
    if [ ! -f "$sidecar" ] || [ ! -x "$sidecar" ]; then
      echo "MT4_SIDECAR $sidecar is not an executable file" >&2
      exit 2
    fi
  done
  IFS=$old_ifs
  set +f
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
sidecar_pids=""
# stop-begin
# docker stop signals only this shell (tini forwards to it), and once this
# shell exits everything left is SIGKILLed. So pass the stop on and wait:
# TERM the sidecar, end the Wine session so the terminal gets its shutdown
# messages and can save, give the sidecar a bounded time to finish, then
# take the wineserver down. All of it fits Docker's 10 s default.
# A stop can arrive while IFS is something else; split the pids on spaces.
default_ifs=$(printf ' \t\nx')
default_ifs=${default_ifs%x}
any_sidecar_alive() {
  IFS=$default_ifs
  for pid in $sidecar_pids; do
    if kill -0 "$pid" 2>/dev/null; then
      return 0
    fi
  done
  return 1
}
stop() {
  IFS=$default_ifs
  rm -f "$ini"
  for pid in $sidecar_pids; do
    kill -TERM "$pid" 2>/dev/null || true
  done
  timeout 5 wineboot --end-session >/dev/null 2>&1 || true
  waited=0
  while any_sidecar_alive && [ "$waited" -lt "${MT4_SIDECAR_STOP_WAIT:-3}" ]; do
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

# Optional processes next to the terminal, as the same user. They share
# the terminal's uid, so each can read anything the terminal can,
# including the broker password in the startup file or a password file,
# and the account the terminal may save in the prefix. That is a limit of
# this hook, not a boundary.
if [ -n "${MT4_SIDECAR:-}" ]; then
  MT4_COMMON_FILES=$(python3 -m mt4runtime common-files --prefix "$WINEPREFIX" --user "$(id -un)")
  mkdir -p "$MT4_COMMON_FILES"
  export MT4_COMMON_FILES
  : >/var/run/mt4/sidecar.pid
  # Split once into the positional parameters (the terminal already has
  # its arguments), so IFS is the default whenever a stop can run.
  set -f
  IFS=:
  # shellcheck disable=SC2086
  set -- $MT4_SIDECAR
  IFS=$default_ifs
  set +f
  for sidecar in "$@"; do
    "$sidecar" &
    sidecar_pids="$sidecar_pids $!"
    echo "$!" >>/var/run/mt4/sidecar.pid
  done
fi

# Any of these processes ending ends the container, so the restart policy
# brings them all back together. The others get the same bounded stop.
while kill -0 "$terminal_pid" 2>/dev/null; do
  for pid in $sidecar_pids; do
    if ! kill -0 "$pid" 2>/dev/null; then
      echo "sidecar exited" >&2
      stop
      exit 1
    fi
  done
  # In the background, so a stop signal runs the trap at once rather than
  # after the sleep.
  sleep 5 &
  wait $! || true
done
echo "terminal exited" >&2
# Same bounded TERM-and-wait for the sidecar as on docker stop.
stop
exit 1
