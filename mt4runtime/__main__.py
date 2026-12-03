# SPDX-License-Identifier: Apache-2.0
"""Command line used by the image scripts."""

from __future__ import annotations

import argparse
import os
import sys

from mt4runtime.startup import (
    StartupConfigError,
    common_files_dir,
    compile_log_ok,
    render_start_ini,
)

from mt4runtime.policy import (
    SetupUrlError,
    WrongTerminalError,
    find_terminal,
    resolve_setup_sha256,
    validate_setup_url,
    verify_setup_sha256,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mt4runtime")
    sub = parser.add_subparsers(dest="cmd", required=True)

    validate = sub.add_parser("validate-url")
    validate.add_argument("--url", required=True)
    validate.add_argument("--allow-unlisted", action="store_true")

    find = sub.add_parser("find-terminal")
    find.add_argument("--prefix", required=True)

    verify = sub.add_parser("verify-sha")
    verify.add_argument("--url", required=True)
    verify.add_argument("--actual", required=True)
    verify.add_argument("--override", default="")

    common = sub.add_parser("common-files")
    common.add_argument("--prefix", required=True)
    common.add_argument("--user", required=True)

    start = sub.add_parser("start-ini")
    start.add_argument("--out", required=True)

    log = sub.add_parser("compile-log")
    log.add_argument("--path", required=True)

    args = parser.parse_args(argv)
    if args.cmd == "common-files":
        try:
            print(common_files_dir(args.prefix, args.user))
        except StartupConfigError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        return 0

    if args.cmd == "start-ini":
        return _start_ini(args.out)

    if args.cmd == "compile-log":
        return _compile_log(args.path)
    if args.cmd == "validate-url":
        try:
            print(validate_setup_url(args.url, allow_unlisted_host=args.allow_unlisted))
        except SetupUrlError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        return 0

    if args.cmd == "verify-sha":
        try:
            expected = resolve_setup_sha256(args.url, args.override)
            verify_setup_sha256(args.actual, expected)
        except SetupUrlError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        print(expected)
        return 0

    try:
        path = find_terminal(args.prefix)
    except WrongTerminalError as exc:
        print(f"refusing {exc.path}", file=sys.stderr)
        return 3
    if path is None:
        print("terminal.exe not found", file=sys.stderr)
        return 1
    print(path)
    return 0


def _password(env: "os._Environ[str]") -> str:
    """MT4_PASSWORD_FILE wins over MT4_PASSWORD.

    A file (a Docker secret) keeps the password out of the container's
    environment and out of `docker inspect`. It is still readable by the
    user the terminal runs as; nothing here hides it from that user.
    """
    if not env.get("MT4_LOGIN", ""):
        # No login asked for: a password file mounted anyway is not used.
        return ""
    path = env.get("MT4_PASSWORD_FILE", "")
    if path:
        with open(path, encoding="utf-8") as handle:
            return handle.read().rstrip("\r\n")
    return env.get("MT4_PASSWORD", "")


def _start_ini(out: str) -> int:
    env = os.environ
    try:
        text = render_start_ini(
            expert=env.get("MT4_EXPERT", ""),
            symbol=env.get("MT4_SYMBOL", ""),
            period=env.get("MT4_PERIOD", ""),
            login=env.get("MT4_LOGIN", ""),
            password=_password(env),
            server=env.get("MT4_SERVER", ""),
            trades=env.get("MT4_EXPERT_TRADES", "0") == "1",
        )
    except OSError as exc:
        print(f"password file: {exc.strerror}", file=sys.stderr)
        return 2
    except UnicodeDecodeError:
        # The exception text quotes a byte of the file; do not print it.
        print("password file: not UTF-8", file=sys.stderr)
        return 2
    except StartupConfigError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    # The file can hold the broker password, so nobody else may read it.
    # Remove whatever is at the path and create a new file there: never
    # follow a link someone else left, never write into their file.
    try:
        os.unlink(out)
    except FileNotFoundError:
        pass
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    # On the descriptor, not the path: the umask may have narrowed the
    # mode, and the path is not looked up again.
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w", newline="\r\n") as handle:
        handle.write(text)
    return 0


def _compile_log(path: str) -> int:
    try:
        raw = open(path, "rb").read()
    except OSError:
        print("compile log is missing", file=sys.stderr)
        return 1
    if raw.startswith(b"\xff\xfe") or raw[1:2] == b"\x00":
        text = raw.decode("utf-16-le", errors="replace")
    else:
        text = raw.decode("utf-8", errors="replace")
    sys.stderr.write(text)
    return 0 if compile_log_ok(text) else 1


if __name__ == "__main__":
    raise SystemExit(main())
