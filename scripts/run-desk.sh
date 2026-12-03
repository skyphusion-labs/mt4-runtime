#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Install the desk (straightedge) into a venv and run it against the
# terminal's Common Files mailbox. The desk source is mounted, not shipped.
#
# The desk's own doctor has to exit 0 before the loop starts. In mt4 mode
# that is `doctor --connect`, which waits for the Expert to answer.
set -eu

SRC="${STRAIGHTEDGE_SOURCE:-/opt/desk/src}"
CONFIG="${STRAIGHTEDGE_CONFIG:?STRAIGHTEDGE_CONFIG is not set}"
VENV="${STRAIGHTEDGE_VENV:-$HOME/desk-venv}"
MODE="${STRAIGHTEDGE_MODE:-mt4}"
PREFIX="${WINEPREFIX:-/home/trader/.mt4}"
log="$HOME/log/desk-install.log"

case "$MODE" in
  mt4 | paper) ;;
  *)
    echo "STRAIGHTEDGE_MODE must be mt4 or paper" >&2
    exit 2
    ;;
esac
if [ ! -f "$SRC/pyproject.toml" ]; then
  echo "desk source $SRC has no pyproject.toml" >&2
  exit 1
fi
if [ ! -f "$CONFIG" ]; then
  echo "desk config $CONFIG is missing" >&2
  exit 1
fi

if [ ! -x "$VENV/bin/python" ]; then
  python3.12 -m venv "$VENV"
fi
# The source mount may be read-only and setuptools writes next to it.
build=$(mktemp -d)
trap 'rm -rf "$build"' EXIT
tar -C "$SRC" --exclude=.git --exclude=.venv --exclude=__pycache__ -cf - . | tar -C "$build" -xf -
"$VENV/bin/python" -m pip install --disable-pip-version-check --quiet --upgrade "$build" >"$log" 2>&1 || {
  echo "desk install failed" >&2
  tail -n 40 "$log" >&2 || true
  exit 1
}
rm -rf "$build"
trap - EXIT

files=$(python3 -m mt4runtime common-files --prefix "$PREFIX" --user "${USER:-$(id -un)}")
mkdir -p "$files"
export MT4_FILES_DIR="$files"
export ACCOUNT_MODE="$MODE"
unset PYTHONPATH

cd "$(dirname "$CONFIG")"
if [ "$MODE" = "mt4" ]; then
  # doctor --connect is one ping. The Expert answers only after the
  # terminal has logged in and the chart has data, which takes a while
  # after a cold start. Retry for a bounded time, then give up.
  wait_s="${STRAIGHTEDGE_DOCTOR_WAIT:-300}"
  start=$(date +%s)
  until "$VENV/bin/python" -m straightedge --config "$CONFIG" doctor --connect; do
    if [ $(($(date +%s) - start)) -ge "$wait_s" ]; then
      echo "doctor did not pass within ${wait_s}s" >&2
      exit 1
    fi
    echo "doctor failed, retrying in 15s" >&2
    sleep 15
  done
else
  "$VENV/bin/python" -m straightedge --config "$CONFIG" doctor
fi
exec "$VENV/bin/python" -m straightedge --config "$CONFIG" run --mode "$MODE" --loop
