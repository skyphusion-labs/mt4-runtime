# mt4-runtime

Linux image that runs Wine, cloudflared, and a MetaTrader 4 terminal.

The terminal is not in the image. On first start the container downloads the
installer from MetaQuotes and runs it under Wine. You accept the MetaQuotes
license by that install. Broker logins stay on the machine, not in this
repository.

The image is linux/amd64. Python 3.12, venv, pip, and git are
installed so a desk package can be installed into a virtualenv at
runtime. That package is not in this image. Wine is pinned to 10.0
because Wine 11 makes
the MetaQuotes installer report a debugger and stop. It publishes no
ports. cloudflared starts only when
`CLOUDFLARE_TUNNEL_TOKEN` is set, and it dials out.

## Expert and sidecar hooks

All optional. With none of these set, the container runs the terminal as
before.

| Variable | Effect |
| --- | --- |
| `MT4_EXPERT_SOURCE` | Path to a mounted `.mq4`. It is copied into `MQL4/Experts` and compiled with MetaEditor under Wine. A clean compile is a fresh `.ex4` and a log that reports 0 errors; MetaEditor's exit code is ignored, because it is 1 on success and 0 on failure. |
| `MT4_EXPERT`, `MT4_SYMBOL`, `MT4_PERIOD` | Attach that Expert to one chart at start. `MT4_EXPERT` defaults to the source's file name. |
| `MT4_EXPERT_TRADES` | `1` lets the Expert trade. Anything else leaves Expert trading off. `1` without an Expert stops the container at start. |
| `MT4_LOGIN`, `MT4_SERVER`, `MT4_PASSWORD_FILE` | Log in at start. All three, or none; without `MT4_LOGIN` no password is read. `MT4_PASSWORD` works too, but then the password is in the container's environment and in `docker inspect`. |
| `MT4_SIDECAR` | One executable, or several joined by `:`, each an absolute path, run next to the terminal with `MT4_COMMON_FILES` set to Terminal Common Files inside the Wine prefix. They take no arguments; use a wrapper script for those. If the terminal or any one of them exits, the others get the stop below and the container exits. |

With any of these set, the terminal starts `/portable`, so its data
folder is the install folder, and it gets a startup file on every start.
That file always states the Experts switches, first: with no Expert,
Experts and Expert trading are off; with one, trading is on only when
`MT4_EXPERT_TRADES=1`. So a profile an earlier start left in the
`mt4-prefix` volume does not decide them. Measured under Wine (build
1492): after a start with trading on, a login-only start showed
AutoTrading off, and the terminal saved the off state.

The startup file holds the broker password. It is written to
`/dev/shm`, a tmpfs, as a new file (any file or link already at the path
is removed first), mode 0600, and deleted `MT4_STARTUP_FILE_TTL` seconds
after the terminal starts (a whole number from 10 to 3600, default 60)
or when the entrypoint exits. `MT4_PASSWORD` is unset before the
terminal and the sidecar start, so it is not in their environment; the
entrypoint's own environment still holds it, readable by the same user
(see the first limit below). `MT4_PASSWORD_FILE` avoids that.

Refused before the terminal starts: `MT4_EXPERT_TRADES=1` without an
Expert, a bad `MT4_STARTUP_FILE_TTL`, an `MT4_SIDECAR` that is not an
executable file, and a startup file `winepath` cannot name.

On `docker stop`, and when the terminal exits on its own, the sidecar
gets SIGTERM and up to `MT4_SIDECAR_STOP_WAIT` seconds (default 3) to
exit (one wait shared by all sidecars, not one each), while the Wine session is ended so the terminal can close cleanly.
Docker allows 10 seconds by default; a wait above about 5 seconds needs a
larger `stop_grace_period` (or `docker stop -t`), or the rest is SIGKILL.

Limits, stated plainly:

* The terminal, the Expert it runs, and the sidecar run as the same user
  (`trader`). Each can read what the others can: the startup file, a
  password file, any secret given to the sidecar, and the account the
  terminal may save in the `mt4-prefix` volume. This is not a boundary
  between them.
* If the terminal does not read the startup file (for example, a first
  start slower than `MT4_STARTUP_FILE_TTL`), the profile kept in the
  volume decides the Experts switches, and the login fails without a
  clear sign. Raise the value for a slow first start.
* The switches cover every Expert, not only `MT4_EXPERT`. A chart that
  an earlier session left in the profile with an Expert on it opens
  too, and that Expert loads (measured). With `MT4_EXPERT_TRADES=1` it
  runs with trading on beside yours. Keep the profile to the charts you
  mean, or start from a fresh `mt4-prefix` volume.
* `/dev/shm` is private to the container unless its IPC namespace is
  shared (`--ipc=host` or `--ipc=container:`). Then other processes can
  reach the startup file's directory.
* With none of the hook variables set, the terminal runs without
  `/portable` and without a startup file, as before, and uses its own
  data folder under `AppData`, not the install folder. The first such
  start copies the install folder's `config`, `profiles` and `MQL4` into
  it (measured), so it inherits the Experts switches, the chart Experts
  and the compiled Experts the last hook start left, with no startup
  file to override them. Later starts keep that copy.
* The Expert initialises only after the terminal is logged in and the
  chart has data. Without a broker login it never answers anything.

## Watching the terminal

`MT4_VNC` puts the display in a browser through noVNC. It is off by
default.

| `MT4_VNC` | Viewers started |
| --- | --- |
| `off` (default) | none |
| `control` | `127.0.0.1:6080`, mouse and keyboard reach the terminal |
| `view` | `127.0.0.1:6081`, view only |
| `both` | both of the above |

Any other value stops the container before Xvfb starts.

Each viewer needs the https origin its page is served from:
`MT4_VNC_ORIGIN_CONTROL` for `control`, `MT4_VNC_ORIGIN_VIEW` for `view`,
both for `both`, for example `https://terminal.example.com` and
`https://terminal-view.example.com`. Several are separated by spaces.
Each must be written as a browser sends it: a lowercase host, and a port
only when it is not the default, 1 to 65535 with no leading zero (`:443`
is refused, because a browser leaves it out and the check compares the
whole string). The old single `MT4_VNC_ORIGIN` is refused by name.
websockify is started with `--auth-plugin ExpectOrigin` and that viewer's
list, so a WebSocket whose `Origin` is not listed, or has none, gets 403.
The lists are separate so the control socket never accepts the view
page's origin: the two hostnames are same-site, so the cookie's SameSite
setting cannot keep them apart. Without the check, any page the viewer's
browser opens while signed in to Access could open the socket with the
Access cookie and drive the terminal (measured with websockify 0.10: a
foreign Origin got 101 before; now a foreign Origin, no Origin, and the
other viewer's origin get 403, and each page's own gets 101). Also set each
Access application's cookie to SameSite Strict.

The page is `/` on either port; it connects and scales to the window on
open. `mandatory.json` fixes the socket to the page's own origin, so a
`?host=` or `?port=` in the URL cannot point the page at another server.
Several people can watch one viewer at once and see the same screen.
On `control` they also share one mouse and one keyboard.

View only is enforced by x11vnc (`-viewonly`), not by the page: input
sent to the view port is dropped by the server (measured: a pointer
move through 6081 left the pointer where it was, the same move through
6080 moved it, measured before the unix socket change). The view viewer also runs with `-nosel`, so the clipboard
does not reach it (from the x11vnc manual; not measured).

The page asks for a password. x11vnc runs with `-rfbport 0 -rfbportv6 -1 -noipv6`, so it has no TCP
listener: it listens on a unix socket in `/var/run/mt4/vnc`, a folder that only
`trader` can enter (mode 0700), and websockify binds `127.0.0.1` and
passes each connection to that socket. Each viewer has its own password,
an 8 character random string (the most the VNC password scheme uses),
made at every container start and kept in the same folder as
`control.password` and `view.password`, mode 0600, owned by `trader`. It
is never printed or logged. There is no lockout behind an 8 character
password, so the Access application on the route stays the main gate. To
read one:

    docker exec -u trader <container> cat /var/run/mt4/vnc/control.password

The container publishes no ports, so the only way in from outside is a
cloudflared route to 6080 or 6081. The password, the Origin check and
the Access application on that route are three separate gates; keep all
three. A route with no Access policy leaves only the password.

`control` is full control of a logged-in terminal. Whoever reaches 6080
can turn AutoTrading on by hand and place orders, past
`MT4_EXPERT_TRADES` and past any check a sidecar makes. It is also the
container's user: the terminal can open files and build and run its own
programs, so a person on 6080 can read the broker password file, the
account saved in the prefix, and the tunnel token in the environment of
the running `cloudflared`. Give that route the tightest Access policy you
have, and give everyone else `view`.

## Who can reach the display and the viewers

The display takes an X cookie (MIT-MAGIC-COOKIE-1). The entrypoint makes
a new one at every start with `xauth`, in `/home/trader/.Xauthority`
(mode 0600, owned by `trader`), starts Xvfb with `-auth` on that file and
no TCP (`-nolisten tcp`), and exports `XAUTHORITY` to the window manager,
Wine, x11vnc and any sidecar. `MT4_XAUTHORITY` moves the file. A process started with `docker exec`
does not get the entrypoint's `XAUTHORITY`: set it to that file, as
`trader`, to use the display from a shell. The start stops if the cookie
file has no entry, so the display never starts without one.

| Who | Display `:99` | Viewer on 6080 or 6081 |
| --- | --- | --- |
| `trader` (the terminal, its Experts, sidecars) | yes, with the cookie | yes, with the viewer password |
| another uid in the container | no: it cannot read the cookie | the page loads and asks for a password; it cannot read the password file or open the socket |
| `root` in the container | yes: root can read any file | yes |
| another container in the same network namespace (an ACI group, or `--network host`) | no: it can reach Xvfb's abstract socket, which the network namespace shares, but it has no cookie | the websockify port on loopback is reachable, and it asks for the password |

An image built on this one may add another uid. That uid cannot use the
display or read the password, so the single-user setup is no longer the
only thing keeping it out. It still shares loopback, so it can reach
6080 and 6081 and is asked for the password like anyone else. Do not run
a viewer with host networking unless you accept that.

The terminal, its Experts and every sidecar run as `trader`, so they can
read the cookie and the passwords. That is unchanged and is not a
boundary between them.

`scripts/authcheck.py` checks all of this in a running container (CI runs
it): another uid is refused on the display, cannot reach the socket or
read either file, and is asked for a password on both viewer ports, while
`trader` succeeds at each of the same steps.

Each viewer restarts on its own if x11vnc or websockify exits; it does
not stop the terminal or the container. A viewer that keeps failing
waits 2, 4, 8 and so on up to 60 seconds between starts, back to 2 after
a start that lasted a minute. Restarts are logged in `~/log/vnc.log`.
Each viewer log is emptied before a start once it passes 1 MB.

Viewer health is not in the container's `HEALTHCHECK`, so a probe that
restarts unhealthy containers never restarts the terminal over a viewer.
`/opt/mt4-runtime/scripts/viewercheck.sh` checks the x11vnc and
websockify processes of each viewer's latest start: exit 1 while one
that was asked for is down, including between restarts.

websockify 0.10 has no switch to stop listing folders, so the image puts
an empty `index.html` in each noVNC folder.

noVNC is v1.6.0, cloned at build and checked against its commit. Its
licences are in `NOTICE`; its `LICENSE.txt` and `docs/LICENSE.*` are in
`/opt/novnc`.

## License

This repository's own files are Apache-2.0. The image also carries
Wine (LGPL-2.1), cloudflared (Apache-2.0), x11vnc (GPL-2.0-or-later),
websockify (LGPL-3.0) and noVNC (MPL-2.0 and others). See `NOTICE`.
MetaTrader 4 is a MetaQuotes program and is not shipped here. See `NOTICE`.

## Build

```sh
docker build -t mt4-runtime:local .
```

## Run

```sh
docker compose up --build
```

`docker compose` uses `seccomp/wine.json`. That is Docker's default
profile plus two allows: `clone3`, and `socket` for `AF_ALG` (38).
Without those, `wineboot` exits at once with
`wine: socket : Function not implemented`. A plain `docker run` needs
`--security-opt seccomp=seccomp/wine.json`.

Set `CLOUDFLARE_TUNNEL_TOKEN` in the environment when you want a tunnel.
Leave it unset to run without one. The Wine prefix is the `mt4-prefix`
volume. Delete that volume to remove the terminal.

`MT4_SETUP_URL` defaults to the MetaQuotes installer on
`download.mql5.com`. The bytes are checked against a sha256 pin. A
different URL has to set `MT4_SETUP_SHA256` as well. That file is a
GUI setup. Silent install flags do not apply. The container drives
the setup window. Set `MT4_ALLOW_UNLISTED_SETUP_HOST=1` only when the
installer host is somewhere else, and only for an https URL.

## Proof

```sh
pip install -r requirements-dev.txt
pytest --cov=mt4runtime --cov-fail-under=100
docker run --rm --entrypoint /opt/mt4-runtime/scripts/smoke.sh mt4-runtime:local
```

The smoke test checks that `wine` and `cloudflared` run, and that
`terminal.exe` is not in the image.

A short-lived Azure build VM is in `infra/azure`. It has no public IP and no
inbound SSH rule. Standard_B2ms in eastus was $0.0832 per hour on 2026-11-10.
Delete the resource group when the run finishes.

## Security

Report a vulnerability to conrad@skyphusion.org. Do not open a public issue
for a vulnerability.
