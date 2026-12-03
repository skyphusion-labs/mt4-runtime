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
| `MT4_EXPERT_TRADES` | `1` lets the Expert trade. Anything else leaves Expert trading off. |
| `MT4_LOGIN`, `MT4_SERVER`, `MT4_PASSWORD_FILE` | Log in at start. All three, or none; without `MT4_LOGIN` no password is read. `MT4_PASSWORD` works too, but then the password is in the container's environment and in `docker inspect`. |
| `MT4_SIDECAR` | An executable run next to the terminal, with `MT4_COMMON_FILES` set to Terminal Common Files inside the Wine prefix. If either process exits, the container exits. |

With any of these set, the terminal starts `/portable`, so its data
folder is the install folder.

The startup file holds the broker password. It is written to `/dev/shm`,
which is a tmpfs in every Docker container, mode 0600, and deleted
`MT4_STARTUP_FILE_TTL` seconds (default 60) after the terminal starts, or
when the entrypoint exits. If a slow first start has not read it by then,
the login fails without a clear sign; raise the value.

`MT4_EXPERT_TRADES=1` without an Expert stops the container at start.

On `docker stop` the sidecar gets SIGTERM and up to
`MT4_SIDECAR_STOP_WAIT` seconds (default 3) to exit, while the Wine
session is ended so the terminal can close cleanly. Keep the sum under
Docker's stop timeout (10 s by default).

Limits, stated plainly:

* The terminal, the Expert it runs, and the sidecar run as the same user
  (`trader`) and start from the same environment. Each can read what the
  others can, including the broker password and any secret given to the
  sidecar. This is not a boundary between them.
* The Expert initialises only after the terminal is logged in and the
  chart has data. Without a broker login it never answers anything.

## License

This repository is Apache-2.0. Wine is LGPL-2.1. cloudflared is Apache-2.0.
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
