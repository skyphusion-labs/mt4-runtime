#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Viewer health, apart from the container's. A viewer is optional, so it
# is not in healthcheck.sh: a probe that restarts unhealthy containers
# would otherwise restart the terminal over a viewer. Exit 0 when every
# viewer that was asked for has both of its processes up (the file holds
# the x11vnc and websockify pids of the latest start), and when none was.
set -eu
for vpid in /var/run/mt4/vnc-*.pid; do
  [ -f "$vpid" ] || continue
  for pid in $(cat "$vpid"); do
    if ! kill -0 "$pid" 2>/dev/null; then
      echo "viewer $(basename "$vpid" .pid) is down" >&2
      exit 1
    fi
  done
done
exit 0
