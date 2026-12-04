#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check, in a running container, that the display and the viewers take only
the runtime user. Run as root next to a container started with MT4_VNC=both
(the entrypoint must have the display up):

    docker exec -e MT4_VNC_ORIGIN_CONTROL=https://c.example.com \
      -e MT4_VNC_ORIGIN_VIEW=https://v.example.com \
      <container> python3 /opt/mt4-runtime/scripts/authcheck.py

Another uid is "nobody". Every refusal is checked next to the same command
run as trader, which has to succeed: a refusal only counts when the same
step is known to work for the user it is meant for.
"""

import base64
import os
import socket
import subprocess
import sys
import time

DISPLAY = os.environ.get("DISPLAY", ":99")
HOME = "/home/trader"
COOKIE = os.environ.get("XAUTHORITY", f"{HOME}/.Xauthority")
VNC_DIR = "/var/run/mt4/vnc"
VIEWERS = {
    "control": (6080, os.environ.get("MT4_VNC_ORIGIN_CONTROL", "https://control.example.com")),
    "view": (6081, os.environ.get("MT4_VNC_ORIGIN_VIEW", "https://view.example.com")),
}
OTHER = "nobody"


def read_frames(sock, want):
    """Collect the payload of unmasked server frames until `want` bytes."""
    data = b""
    buf = b""
    while len(data) < want:
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf += chunk
        while len(buf) >= 2:
            length = buf[1] & 0x7F
            head = 2
            if length == 126:
                if len(buf) < 4:
                    break
                length = int.from_bytes(buf[2:4], "big")
                head = 4
            if len(buf) < head + length:
                break
            data += buf[head : head + length]
            buf = buf[head + length :]
    return data


def send_frame(sock, payload):
    mask = os.urandom(4)
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    sock.sendall(bytes([0x82, 0x80 | len(payload)]) + mask + masked)


def security_types(sock):
    """The RFB security types a server offers, after the version exchange."""
    banner = read_frames(sock, 12)
    if not banner.startswith(b"RFB 003."):
        raise SystemExit(f"no RFB banner: {banner!r}")
    send_frame(sock, b"RFB 003.008\n")
    # Frames may split or join the reply: ask for a count, then the types.
    got = read_frames(sock, 2)
    count = got[0]
    types = list(got[1 : 1 + count])
    return types


def child_ws(port, origin):
    sock = socket.create_connection(("127.0.0.1", port), timeout=10)
    key = base64.b64encode(os.urandom(16)).decode()
    sock.sendall(
        (
            "GET /websockify HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
            f"Sec-WebSocket-Protocol: binary\r\nOrigin: {origin}\r\n\r\n"
        ).encode()
    )
    head = b""
    while b"\r\n\r\n" not in head:
        chunk = sock.recv(1)
        if not chunk:
            raise SystemExit("closed before the upgrade")
        head += chunk
    if b" 101 " not in head.split(b"\r\n")[0]:
        raise SystemExit(f"no upgrade: {head.split(chr(13).encode())[0]!r}")
    types = security_types(sock)
    print(types)
    # 2 is VNC password authentication; 1 is none.
    return 0 if types == [2] else 1


def child_unix(path):
    sock = socket.socket(socket.AF_UNIX)
    sock.settimeout(10)
    sock.connect(path)
    banner = sock.recv(12)
    print(banner)
    return 0 if banner.startswith(b"RFB 003.") else 1


def child_tcp(port):
    try:
        socket.create_connection(("127.0.0.1", port), timeout=3).close()
    except OSError:
        return 1
    return 0


def listeners():
    """Every TCP listening address from /proc/net/tcp and tcp6, as host:port."""
    found = set()
    for path, width in (("/proc/net/tcp", 8), ("/proc/net/tcp6", 32)):
        with open(path) as fh:
            next(fh)
            for line in fh:
                fields = line.split()
                if fields[3] != "0A":
                    continue
                addr, port = fields[1].split(":")
                if width == 8:
                    raw = bytes.fromhex(addr)[::-1]
                    host = ".".join(str(b) for b in raw)
                else:
                    host = "v6:" + addr
                found.add(f"{host}:{int(port, 16)}")
    return found


def run(user, *args, env=None):
    cmd = [sys.executable, "-I", __file__, *args]
    return subprocess.run(
        cmd,
        user=user,
        extra_groups=[],
        env=env or {},
        capture_output=True,
        text=True,
        check=False,
    )


def xdpyinfo(user, cookie):
    env = {"PATH": os.environ["PATH"], "DISPLAY": DISPLAY}
    if cookie:
        env["XAUTHORITY"] = cookie
    return subprocess.run(
        ["xdpyinfo"],
        user=user,
        extra_groups=[],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


failures = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f" ({detail})" if detail and not ok else ""))
    if not ok:
        failures.append(name)


def main():
    # 1. The display, for trader (works) and another uid (refused).
    deadline = time.time() + 90
    while time.time() < deadline:
        if xdpyinfo("trader", COOKIE).returncode == 0:
            break
        time.sleep(1)
    check("trader reaches the display with its cookie", xdpyinfo("trader", COOKIE).returncode == 0)
    check("trader without the cookie is refused", xdpyinfo("trader", "").returncode != 0)
    check("another uid without a cookie is refused", xdpyinfo(OTHER, "").returncode != 0)
    own = "/tmp/authcheck-guess"
    subprocess.run(["rm", "-f", own], check=False)
    subprocess.run(
        ["xauth", "-q", "-f", own, "add", DISPLAY, ".", "0" * 32],
        user=OTHER,
        extra_groups=[],
        env={"PATH": os.environ["PATH"]},
        check=False,
    )
    check("another uid with a cookie of its own is refused", xdpyinfo(OTHER, own).returncode != 0)
    check(
        "another uid cannot read trader's cookie",
        subprocess.run(["cat", COOKIE], user=OTHER, extra_groups=[], capture_output=True).returncode
        != 0,
    )
    check("another uid cannot use trader's cookie path", xdpyinfo(OTHER, COOKIE).returncode != 0)
    mode = oct(os.stat(COOKIE).st_mode & 0o777)
    check("the cookie file is 0600 and trader's", mode == "0o600" and os.stat(COOKIE).st_uid == 1000, mode)

    # 2. The viewers.
    for name, (port, origin) in VIEWERS.items():
        sock = f"{VNC_DIR}/{name}.sock"
        deadline = time.time() + 60
        while time.time() < deadline and not os.path.exists(sock):
            time.sleep(1)
        check(f"{name}: trader reaches the socket", run("trader", "unix", sock).returncode == 0)
        # Through websockify the socket must also carry a whole RFB exchange.
        res = run("trader", "ws", str(port), origin)
        check(f"{name}: the socket works through websockify", res.returncode == 0, res.stdout + res.stderr)
        check(f"{name}: another uid cannot reach the socket", run(OTHER, "unix", sock).returncode != 0)
        pw = f"{VNC_DIR}/{name}.password"
        check(
            f"{name}: another uid cannot read the password",
            subprocess.run(["cat", pw], user=OTHER, extra_groups=[], capture_output=True).returncode != 0,
        )
        check(f"{name}: the password file is 0600", oct(os.stat(pw).st_mode & 0o777) == "0o600")
        # The viewer page, as any uid on loopback sees it: it must ask for a password.
        for who in ("trader", OTHER):
            res = run(who, "ws", str(port), origin)
            check(f"{name}: {who} on {port} is asked for a password", res.returncode == 0, res.stdout + res.stderr)
        for tcp in (5900, 5901):
            check(f"nothing listens on TCP {tcp}", run("trader", "tcp", str(tcp)).returncode == 1)
    want = {"127.0.0.1:6080", "127.0.0.1:6081"}
    got = listeners()
    check("the only TCP listeners are the two viewer ports on loopback", got == want, str(sorted(got)))
    st = os.stat(VNC_DIR)
    check(
        "the viewer folder is 0700 and trader's",
        st.st_mode & 0o777 == 0o700 and st.st_uid == 1000,
        oct(st.st_mode & 0o777),
    )
    if failures:
        print("authcheck failed: " + ", ".join(failures))
        return 1
    print("authcheck ok")
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    if args and args[0] == "ws":
        sys.exit(child_ws(int(args[1]), args[2]))
    if args and args[0] == "unix":
        sys.exit(child_unix(args[1]))
    if args and args[0] == "tcp":
        sys.exit(child_tcp(int(args[1])))
    sys.exit(main())
