# Changelog

## Unreleased

Hardening: the display and the viewers no longer depend on there being
one user in the container. Xvfb starts with `-auth` and a cookie made at
every start (`/home/trader/.Xauthority`, 0600), and `XAUTHORITY` is
exported to every process that uses the display. x11vnc no longer runs
with `-nopw` and no longer listens on TCP: it listens on a unix socket in
a 0700 folder and requires a per-viewer password (`control.password`,
`view.password`, 0600, new at every start), which noVNC asks for.
websockify passes to the socket with `--unix-target`. The viewer ports
and the Origin check are unchanged. `scripts/authcheck.py` proves in the
built image that another uid is refused, and CI runs it. The README says
who can reach what and where the password is.

Hardening: everything under `/opt/mt4-runtime` is now owned by root and
not writable by `trader` (0755 directories and scripts, 0644 other files).
Root runs the entrypoint and the healthcheck, so the scripts it runs are
owned by root. A test reads the Dockerfile and entrypoint for any
ownership handoff of those paths, and `smoke.sh` checks ownership in the
built image.

A container restart no longer blocks Xvfb. The entrypoint removes the
previous run's `/tmp/.X99-lock` and `/tmp/.X11-unix/X99` before it starts
Xvfb, unless the pid in the lock is a running Xvfb (a bare pid check is
not enough: a new pid namespace reuses low pids).

Optional Expert, startup-file and sidecar hooks. `MT4_EXPERT_SOURCE`
compiles a mounted Expert with MetaEditor under Wine and trusts only a
fresh `.ex4` and a 0-error log. Every hook start writes a startup file
(0600, a new file in `/dev/shm`) whose first lines state the Experts
switches: off without an Expert, and trading off unless
`MT4_EXPERT_TRADES=1`. It can also log in (`MT4_PASSWORD_FILE`
preferred) and attach the Expert to one chart. `MT4_SIDECAR` runs one
process next to the terminal with `MT4_COMMON_FILES` set; on stop it
gets SIGTERM and a bounded wait. Bad settings are refused before the
terminal starts. The terminal and the sidecar share one user and are not
isolated from each other. Without these variables the container behaves
as before. Measured under Wine: the startup file's Experts-off lines win
over a profile saved with trading on; an Expert left on another chart in
the profile loads under the same switches; and the first start without
hooks copies the install folder's settings, so it inherits them.

`MT4_VNC` (`off`, `control`, `view`, `both`; default `off`) serves the
display in a browser through noVNC: control on `127.0.0.1:6080`, view
only on `127.0.0.1:6081` (x11vnc `-viewonly`, measured to drop input).
Both bind loopback only with no password; a cloudflared route behind
Cloudflare Access is the only way in. A viewer that exits restarts on
its own, backing off to 60 s, and never stops the terminal; its logs are
capped at 1 MB. The healthcheck checks the viewer processes, not the
restart loop. noVNC v1.6.0 is pinned by commit.
`MT4_VNC_ORIGIN_CONTROL` and `MT4_VNC_ORIGIN_VIEW` are required with
their viewers and passed to that viewer's websockify `ExpectOrigin`
plugin: a WebSocket from any other Origin, none, or the other viewer's
page gets 403 (measured), so another site cannot drive the terminal with
the operator's Access cookie. Each origin must be as a browser sends it
(lowercase host, port 1 to 65535, not 443). `mandatory.json` pins the page's socket to
its own origin. The view viewer runs with `-nosel`. noVNC subfolders no
longer list. Viewer health moved out of the container healthcheck into
`scripts/viewercheck.sh`. noVNC's licence texts ship in the image and
NOTICE names all of its licences and where the GPL and LGPL sources are.
`MT4_SIDECAR` now takes several executables joined by `:`, each an
absolute path; any one
exiting gives the others the same bounded stop and ends the container.
A sidecar exiting now runs that stop (TERM to the rest, end the Wine
session) where it used to kill the wineserver at once.

## 0.1.5

`seccomp/wine.json` replaces `seccomp=unconfined`. The file is Docker's
default profile with two changes: `clone3` is allowed, and `socket` is
allowed for `AF_ALG` (address family 38). The default returns ENOSYS for
`clone3` and omits that address family. Wine exits on that with
`wine: socket : Function not implemented`.

## 0.1.4

Python 3.12, venv, pip, and git are installed so a desk package that
requires Python 3.12 can be installed into a virtualenv at runtime.
That package is not in the image, and the MetaTrader5 Python package
is not installed.

## 0.1.3

The default installer download is checked against a sha256 pin, not
only a minimum size. A different URL has to bring MT4_SETUP_SHA256.
The pin is the 2026-11-10 download of mt4oldsetup.exe, 4702512 bytes.

## 0.1.2

The current MetaQuotes setup file is a GUI installer. Inno Setup silent
flags do not apply, so the run waited until the task timed out.
The container now bounds Wine startup and drives the setup window.
Wine 11 trips that installer's debugger check. The image pins
WineHQ stable at 10.0.0.0.
It looks for terminal.exe only. A lone terminal64.exe is refused.
After terminal.exe appears, the installer is left running until it
exits, or until the file count in its directory stays the same for
15 seconds. Docker's default seccomp
profile blocks Wine's server socket, so compose and CI lift it.

## 0.1.1

The Ubuntu 24.04 base image already has a user at uid 1000. Remove that
user before creating `trader`, so the image build can finish.

## 0.1.0

Initial image. Wine and cloudflared are installed at build time.
MetaTrader 4 is downloaded by the operator at start and is not stored in
the image.
