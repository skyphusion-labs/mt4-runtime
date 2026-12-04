#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
set -eu
command -v wine
command -v cloudflared
command -v git
command -v python3.12
command -v x11vnc
command -v websockify
command -v xauth
# The viewers need a unix socket on both sides and a password file.
x11vnc -help 2>&1 | grep -q -e '-unixsock'
x11vnc -help 2>&1 | grep -q -e '-passwdfile'
x11vnc -help 2>&1 | grep -q -e '-rfbportv6'
x11vnc -help 2>&1 | grep -q -e '-noipv6'
websockify --help 2>&1 | grep -q -e '--unix-target'
test -f /opt/novnc/vnc.html
test -f /opt/novnc/defaults.json
test -f /opt/novnc/mandatory.json
test -f /opt/novnc/docs/LICENSE.MPL-2.0
test -f /opt/novnc/app/index.html
wine --version
cloudflared --version
git --version
py=$(python3.12 -c 'import sys; print("%d.%d" % sys.version_info[:2])')
if [ "$py" != "3.12" ]; then
  echo "python is $py, want 3.12" >&2
  exit 1
fi
python3.12 -m venv --help >/dev/null
python3.12 -m pip --version
python3 -m mt4runtime validate-url \
  --url "https://download.mql5.com/cdn/web/metaquotes.software.corp/mt4/mt4oldsetup.exe" \
  >/dev/null
found=$(python3 -m mt4runtime find-terminal --prefix "${WINEPREFIX:-/home/trader/.mt4}" || true)
if [ -n "$found" ]; then
  echo "terminal.exe must not be baked into the image" >&2
  exit 1
fi
# Root runs everything under /opt/mt4-runtime, so it must be root-owned and
# not writable by group or others.
bad=$(find /opt/mt4-runtime \( ! -user root -o ! -group root -o -perm /022 \) -print)
if [ -n "$bad" ]; then
  echo "not root-owned or writable by others: $bad" >&2
  exit 1
fi
echo "smoke ok"
