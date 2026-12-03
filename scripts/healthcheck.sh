#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
set -eu
pidfile=/var/run/mt4/xvfb.pid
if [ ! -f "$pidfile" ]; then
  echo "xvfb pid file is missing" >&2
  exit 1
fi
pid=$(cat "$pidfile")
kill -0 "$pid"
if [ -f /var/run/mt4/tunnel.requested ]; then
  tpid=$(cat /var/run/mt4/cloudflared.pid)
  kill -0 "$tpid"
fi
# A viewer is optional. One that was asked for has both of its processes
# up: the file holds the x11vnc and websockify pids of the latest start.
for vpid in /var/run/mt4/vnc-*.pid; do
  [ -f "$vpid" ] || continue
  for pid in $(cat "$vpid"); do
    kill -0 "$pid"
  done
done
exit 0
