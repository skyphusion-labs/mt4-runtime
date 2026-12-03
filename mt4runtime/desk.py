# SPDX-License-Identifier: Apache-2.0
"""Rules for running a desk Expert and its bot next to the terminal.

The desk is a separate program (straightedge). This image does not ship it.
These helpers only decide paths and the terminal startup file.
"""

from __future__ import annotations

import os
import re

PERIODS = frozenset({"M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1", "MN1"})
_SYMBOL = re.compile(r"^[A-Za-z0-9._#-]{1,32}$")
_EXPERT = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_ -]{0,63}$")
_SERVER = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_LOGIN = re.compile(r"^[0-9]{1,20}$")
_USER = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class DeskConfigError(ValueError):
    """A desk setting this image will not pass to the terminal."""


def common_files_dir(prefix: str, user: str) -> str:
    """Return Terminal Common Files inside a Wine prefix.

    That is where the Expert's FILE_COMMON mailbox lives, so the bot's
    MT4_FILES_DIR points here.
    """
    if not prefix or not prefix.strip():
        raise DeskConfigError("prefix is empty")
    if not _USER.match(user or ""):
        raise DeskConfigError("wine user name is not plain")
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
    if "\n" in text or "\r" in text or "\x00" in text:
        raise DeskConfigError(f"{name} must be one line")
    return text


def render_start_ini(
    *,
    expert: str = "",
    symbol: str = "",
    period: str = "",
    login: str = "",
    password: str = "",
    server: str = "",
) -> str:
    """Return a terminal.exe startup file, or raise DeskConfigError.

    MT4 reads flat key=value lines. The Expert is attached to one chart of
    symbol and period. Expert trading is enabled without the confirm dialog,
    because nobody is at the Xvfb display to click it. The bot keeps its own
    gates (risk, confirm, live) in front of every order.
    """
    lines: list[str] = []
    if login or password or server:
        if not (login and password and server):
            raise DeskConfigError("login, password and server go together")
        if not _LOGIN.match(login):
            raise DeskConfigError("login must be digits")
        if not _SERVER.match(server):
            raise DeskConfigError("server name is not plain")
        lines += [
            f"Login={login}",
            f"Password={_value('password', password)}",
            f"Server={server}",
        ]
    if expert:
        if not _EXPERT.match(expert):
            raise DeskConfigError("expert name is not plain")
        if not _SYMBOL.match(symbol or ""):
            raise DeskConfigError("an expert needs a plain symbol")
        if (period or "").upper() not in PERIODS:
            raise DeskConfigError("an expert needs a period such as H1")
        lines += [
            "ExpertsEnable=true",
            "ExpertsDllImport=false",
            "ExpertsExpImport=false",
            "ExpertsTrades=true",
            "ExpertsTradesConfirm=false",
            f"Symbol={symbol}",
            f"Period={period.upper()}",
            f"Expert={expert}",
        ]
    if not lines:
        raise DeskConfigError("nothing to put in the startup file")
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
