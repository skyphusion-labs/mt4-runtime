# SPDX-License-Identifier: Apache-2.0
import os
import stat
from pathlib import Path

import pytest

from mt4runtime.__main__ import main
from mt4runtime.desk import (
    DeskConfigError,
    common_files_dir,
    compile_log_ok,
    render_start_ini,
)

ROOT = Path(__file__).resolve().parents[1]
DESK_ENV = ("MT4_EXPERT", "MT4_SYMBOL", "MT4_PERIOD", "MT4_LOGIN", "MT4_PASSWORD", "MT4_SERVER")


@pytest.fixture
def clean_env(monkeypatch):
    for name in DESK_ENV:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_common_files_is_under_the_wine_user(tmp_path):
    got = common_files_dir(str(tmp_path), "trader")
    assert got == str(
        tmp_path
        / "drive_c/users/trader/AppData/Roaming/MetaQuotes/Terminal/Common/Files"
    )


@pytest.mark.parametrize("prefix,user", [("", "trader"), ("  ", "trader"), ("/p", ""), ("/p", "../x"), ("/p", "a/b")])
def test_common_files_refuses(prefix, user):
    with pytest.raises(DeskConfigError):
        common_files_dir(prefix, user)


def test_start_ini_attaches_the_expert_with_trading_on():
    text = render_start_ini(expert="Mt4RiskBot", symbol="EURUSD", period="h1")
    lines = text.splitlines()
    assert "Expert=Mt4RiskBot" in lines
    assert "Symbol=EURUSD" in lines
    assert "Period=H1" in lines
    assert "ExpertsEnable=true" in lines
    assert "ExpertsTrades=true" in lines
    assert "ExpertsTradesConfirm=false" in lines
    assert "ExpertsDllImport=false" in lines
    assert not any(line.startswith("Password=") for line in lines)


def test_start_ini_login():
    text = render_start_ini(login="123", password="p w;x", server="Broker-Demo")
    assert text == "Login=123\nPassword=p w;x\nServer=Broker-Demo\n"


@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        {"login": "123"},
        {"login": "12a", "password": "p", "server": "s"},
        {"login": "123", "password": "p", "server": "bad server"},
        {"login": "123", "password": "p\nExpert=x", "server": "s"},
        {"login": "123", "password": "p\r", "server": "s"},
        {"login": "123", "password": "p\x00", "server": "s"},
        {"expert": "../x", "symbol": "EURUSD", "period": "H1"},
        {"expert": "Bot", "symbol": "", "period": "H1"},
        {"expert": "Bot", "symbol": "EUR USD", "period": "H1"},
        {"expert": "Bot", "symbol": "EURUSD", "period": "H2"},
        {"expert": "Bot", "symbol": "EURUSD", "period": ""},
    ],
)
def test_start_ini_refuses(kwargs):
    with pytest.raises(DeskConfigError):
        render_start_ini(**kwargs)


@pytest.mark.parametrize(
    "text,ok",
    [
        ("Mt4RiskBot.mq4 : information: Result: 0 errors, 0 warnings", True),
        ("Result: 2 errors, 0 warnings", False),
        ("0 error(s), 0 warning(s)", True),
        ("1 error(s), 0 warning(s)", False),
        ("compiling... 0 errors, 1 warnings", True),
        ("3 errors, 1 warnings", False),
        ("", False),
        ("Result: 1 errors\nResult: 0 errors, 0 warnings", True),
    ],
)
def test_compile_log(text, ok):
    assert compile_log_ok(text) is ok


def test_cli_common_files(tmp_path, capsys):
    assert main(["common-files", "--prefix", str(tmp_path), "--user", "trader"]) == 0
    assert capsys.readouterr().out.strip().endswith("Common/Files")
    assert main(["common-files", "--prefix", str(tmp_path), "--user", "a/b"]) == 2


def test_cli_start_ini_is_private(tmp_path, clean_env):
    out = tmp_path / "start.ini"
    out.write_text("old")
    os.chmod(out, 0o644)
    clean_env.setenv("MT4_EXPERT", "Mt4RiskBot")
    clean_env.setenv("MT4_SYMBOL", "XAUUSD")
    clean_env.setenv("MT4_PERIOD", "M15")
    clean_env.setenv("MT4_LOGIN", "42")
    clean_env.setenv("MT4_PASSWORD", "secret")
    clean_env.setenv("MT4_SERVER", "Demo-Server")
    assert main(["start-ini", "--out", str(out)]) == 0
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    raw = out.read_bytes()
    assert b"\r\n" in raw
    assert b"Password=secret\r\n" in raw
    assert b"Expert=Mt4RiskBot\r\n" in raw


def test_cli_start_ini_refuses(tmp_path, clean_env, capsys):
    out = tmp_path / "start.ini"
    assert main(["start-ini", "--out", str(out)]) == 2
    assert not out.exists()
    assert "nothing" in capsys.readouterr().err


def test_cli_compile_log(tmp_path):
    utf16 = tmp_path / "a.log"
    utf16.write_bytes("Result: 0 errors, 0 warnings".encode("utf-16"))
    assert main(["compile-log", "--path", str(utf16)]) == 0
    bare16 = tmp_path / "b.log"
    bare16.write_bytes("Result: 1 errors, 0 warnings".encode("utf-16-le"))
    assert main(["compile-log", "--path", str(bare16)]) == 1
    plain = tmp_path / "c.log"
    plain.write_text("Result: 0 errors, 0 warnings")
    assert main(["compile-log", "--path", str(plain)]) == 0
    assert main(["compile-log", "--path", str(tmp_path / "missing.log")]) == 1


def test_desk_scripts_are_wired():
    entry = (ROOT / "entrypoint.sh").read_text()
    assert "scripts/deploy-expert.sh" in entry
    assert "scripts/run-desk.sh" in entry
    assert "unset MT4_PASSWORD" in entry
    assert "env -i" in entry
    desk = (ROOT / "scripts" / "run-desk.sh").read_text()
    assert "doctor --connect" in desk
    assert "i-accept-risk" not in desk
