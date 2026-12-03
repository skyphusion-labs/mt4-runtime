# SPDX-License-Identifier: Apache-2.0
"""Rules for the terminal startup file, an operator's Expert, and Common Files.

The image ships no Expert. These helpers only decide paths and the startup
file for one the operator mounts.
"""

from __future__ import annotations

import os
import re
import unicodedata

PERIODS = frozenset({"M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1", "MN1"})
_SYMBOL = re.compile(r"^[A-Za-z0-9._#-]{1,32}$")
_EXPERT = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_ -]{0,63}$")
_SERVER = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_LOGIN = re.compile(r"^[0-9]{1,20}$")
_USER = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class StartupConfigError(ValueError):
    """A startup setting this image will not pass to the terminal."""


def common_files_dir(prefix: str, user: str) -> str:
    """Return Terminal Common Files inside a Wine prefix.

    FILE_COMMON paths in an Expert resolve here.
    """
    if not prefix or not prefix.strip():
        raise StartupConfigError("prefix is empty")
    if not _USER.fullmatch(user or ""):
        raise StartupConfigError("wine user name is not plain")
    return os.path.join(
        os.path.abspath(prefix),
        "drive_c",
        "users",
        user,
        "AppData",
        "Roaming",
        "MetaQuotes",
        "Terminal",
        "Common",
        "Files",
    )


def _value(name: str, text: str) -> str:
    # Any control character, not just line breaks: a reader that takes
    # Ctrl-Z as end of file would drop every line after this one. Cc is
    # C0, DEL and C1 (NEL among them); Zl and Zp are U+2028 and U+2029,
    # which some readers also end a line at.
    if any(unicodedata.category(char) in ("Cc", "Zl", "Zp") for char in text):
        raise StartupConfigError(f"{name} must not contain control characters")
    return text


def render_start_ini(
    *,
    expert: str = "",
    symbol: str = "",
    period: str = "",
    login: str = "",
    password: str = "",
    server: str = "",
    trades: bool = False,
) -> str:
    """Return a terminal.exe startup file, or raise StartupConfigError.

    MT4 reads flat key=value lines. Every file states the Experts settings,
    first, so the switch does not depend on what an earlier start left in
    the profile. With no Expert, Experts are off. With one, it is attached
    to one chart of symbol and period, and Expert trading stays off unless
    trades is True; then it is on without the confirm dialog, because
    nobody is at the Xvfb display to click it. Whatever gates the Expert's
    orders after that is the operator's concern.
    """
    lines: list[str] = []
    if expert:
        if not _EXPERT.fullmatch(expert):
            raise StartupConfigError("expert name is not plain")
        if not _SYMBOL.fullmatch(symbol or ""):
            raise StartupConfigError("an expert needs a plain symbol")
        if (period or "").upper() not in PERIODS:
            raise StartupConfigError("an expert needs a period such as H1")
        lines += [
            "ExpertsEnable=true",
            "ExpertsDllImport=false",
            "ExpertsExpImport=false",
            f"ExpertsTrades={'true' if trades else 'false'}",
            "ExpertsTradesConfirm=false",
        ]
    elif trades:
        raise StartupConfigError("trading needs an expert")
    else:
        lines += [
            "ExpertsEnable=false",
            "ExpertsDllImport=false",
            "ExpertsExpImport=false",
            "ExpertsTrades=false",
        ]
    if login or password or server:
        if not (login and password and server):
            raise StartupConfigError("login, password and server go together")
        if not _LOGIN.fullmatch(login):
            raise StartupConfigError("login must be digits")
        if not _SERVER.fullmatch(server):
            raise StartupConfigError("server name is not plain")
        lines += [
            f"Login={login}",
            f"Password={_value('password', password)}",
            f"Server={server}",
        ]
    if expert:
        lines += [f"Symbol={symbol}", f"Period={period.upper()}", f"Expert={expert}"]
    return "\n".join(lines) + "\n"


def compile_log_ok(text: str) -> bool:
    """True when a MetaEditor log reports 0 errors.

    MetaEditor's exit code is not a result: it is 1 on a clean compile and
    0 on a failed one. Only the log and the .ex4 count.
    """
    err = r"errors?(?:\(s\))?"
    found = re.findall(r"Result:?\s*(\d+)\s+" + err, text, flags=re.IGNORECASE)
    if not found:
        found = re.findall(r"(\d+)\s+" + err + r",\s*\d+\s+warn", text, flags=re.IGNORECASE)
    return bool(found) and int(found[-1]) == 0
