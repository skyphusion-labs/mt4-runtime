# SPDX-License-Identifier: Apache-2.0
import os
import stat
from pathlib import Path

import pytest

from mt4runtime.__main__ import main
from mt4runtime.startup import (
    StartupConfigError,
    common_files_dir,
    compile_log_ok,
    render_start_ini,
)

ROOT = Path(__file__).resolve().parents[1]
STARTUP_ENV = (
    "MT4_EXPERT",
    "MT4_SYMBOL",
    "MT4_PERIOD",
    "MT4_LOGIN",
    "MT4_PASSWORD",
    "MT4_PASSWORD_FILE",
    "MT4_SERVER",
    "MT4_EXPERT_TRADES",
)


@pytest.fixture
def clean_env(monkeypatch):
    for name in STARTUP_ENV:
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
    with pytest.raises(StartupConfigError):
        common_files_dir(prefix, user)


def test_start_ini_attaches_the_expert_with_trading_off_by_default():
    text = render_start_ini(expert="MyExpert", symbol="EURUSD", period="h1")
    lines = text.splitlines()
    assert "Expert=MyExpert" in lines
    assert "Symbol=EURUSD" in lines
    assert "Period=H1" in lines
    assert "ExpertsEnable=true" in lines
    assert "ExpertsTrades=false" in lines
    assert "ExpertsTradesConfirm=false" in lines
    assert "ExpertsDllImport=false" in lines
    assert not any(line.startswith("Password=") for line in lines)


def test_start_ini_trading_is_opt_in():
    text = render_start_ini(expert="MyExpert", symbol="EURUSD", period="H1", trades=True)
    assert "ExpertsTrades=true" in text.splitlines()
    with pytest.raises(StartupConfigError):
        render_start_ini(login="1", password="p", server="s", trades=True)


def test_start_ini_login_only_turns_experts_off_first():
    text = render_start_ini(login="123", password="p w;x", server="Broker-Demo")
    assert text == (
        "ExpertsEnable=false\nExpertsDllImport=false\nExpertsExpImport=false\n"
        "ExpertsTrades=false\nLogin=123\nPassword=p w;x\nServer=Broker-Demo\n"
    )


def test_start_ini_with_nothing_still_turns_experts_off():
    lines = render_start_ini().splitlines()
    assert "ExpertsEnable=false" in lines
    assert "ExpertsTrades=false" in lines


def test_start_ini_experts_lines_come_before_the_password():
    lines = render_start_ini(
        expert="MyExpert", symbol="EURUSD", period="H1", login="1", password="p", server="s"
    ).splitlines()
    password_at = next(i for i, line in enumerate(lines) if line.startswith("Password="))
    for key in ("ExpertsEnable=", "ExpertsTrades=", "ExpertsDllImport="):
        assert next(i for i, line in enumerate(lines) if line.startswith(key)) < password_at


@pytest.mark.parametrize(
    "kwargs",
    [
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
        # fullmatch: one trailing newline is not plain either.
        {"expert": "Bot", "symbol": "EURUSD\n", "period": "H1"},
        {"expert": "Bot\n", "symbol": "EURUSD", "period": "H1"},
        {"login": "123\n", "password": "p", "server": "s"},
        {"login": "123", "password": "p", "server": "s\n"},
        # every control character in the password, not only line breaks
        {"login": "123", "password": "p\x1a", "server": "s"},
        {"login": "123", "password": "p\x0c", "server": "s"},
        {"login": "123", "password": "p\x0b", "server": "s"},
        {"login": "123", "password": "p\t", "server": "s"},
        {"login": "123", "password": "p\x7f", "server": "s"},
        # C1 controls and the Unicode line and paragraph separators
        {"login": "123", "password": "p\x85", "server": "s"},
        {"login": "123", "password": "p\x9b", "server": "s"},
        {"login": "123", "password": "p\u2028", "server": "s"},
        {"login": "123", "password": "p\u2029", "server": "s"},
    ],
)
def test_start_ini_refuses(kwargs):
    with pytest.raises(StartupConfigError):
        render_start_ini(**kwargs)


@pytest.mark.parametrize(
    "text,ok",
    [
        ("MyExpert.mq4 : information: Result: 0 errors, 0 warnings", True),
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
    os.chmod(out, 0o700)
    clean_env.setenv("MT4_EXPERT", "MyExpert")
    clean_env.setenv("MT4_EXPERT_TRADES", "1")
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
    assert b"Expert=MyExpert\r\n" in raw
    assert b"ExpertsTrades=true\r\n" in raw


def test_cli_start_ini_reads_a_password_file(tmp_path, clean_env):
    secret = tmp_path / "pw"
    secret.write_text("from-file\n")
    out = tmp_path / "start.ini"
    clean_env.setenv("MT4_LOGIN", "42")
    clean_env.setenv("MT4_PASSWORD", "from-env")
    clean_env.setenv("MT4_PASSWORD_FILE", str(secret))
    clean_env.setenv("MT4_SERVER", "Demo-Server")
    assert main(["start-ini", "--out", str(out)]) == 0
    raw = out.read_bytes()
    assert b"Password=from-file\r\n" in raw
    assert b"from-env" not in raw


def test_cli_start_ini_ignores_a_password_without_a_login(tmp_path, clean_env):
    out = tmp_path / "start.ini"
    clean_env.setenv("MT4_PASSWORD_FILE", str(tmp_path / "not-read"))
    clean_env.setenv("MT4_PASSWORD", "from-env")
    clean_env.setenv("MT4_EXPERT", "MyExpert")
    clean_env.setenv("MT4_SYMBOL", "EURUSD")
    clean_env.setenv("MT4_PERIOD", "H1")
    assert main(["start-ini", "--out", str(out)]) == 0
    raw = out.read_bytes()
    assert b"Password" not in raw
    assert b"Login" not in raw


def test_cli_start_ini_missing_password_file(tmp_path, clean_env, capsys):
    out = tmp_path / "start.ini"
    clean_env.setenv("MT4_LOGIN", "42")
    clean_env.setenv("MT4_PASSWORD_FILE", str(tmp_path / "nope"))
    clean_env.setenv("MT4_SERVER", "Demo-Server")
    assert main(["start-ini", "--out", str(out)]) == 2
    assert not out.exists()
    assert "password file" in capsys.readouterr().err


def test_cli_start_ini_refuses(tmp_path, clean_env, capsys):
    out = tmp_path / "start.ini"
    clean_env.setenv("MT4_EXPERT_TRADES", "1")
    assert main(["start-ini", "--out", str(out)]) == 2
    assert not out.exists()
    assert "trading needs an expert" in capsys.readouterr().err


def test_cli_start_ini_does_not_follow_a_link(tmp_path, clean_env):
    target = tmp_path / "elsewhere"
    target.write_text("untouched")
    out = tmp_path / "start.ini"
    out.symlink_to(target)
    clean_env.setenv("MT4_LOGIN", "42")
    clean_env.setenv("MT4_PASSWORD", "secret")
    clean_env.setenv("MT4_SERVER", "Demo-Server")
    assert main(["start-ini", "--out", str(out)]) == 0
    assert target.read_text() == "untouched"
    assert not out.is_symlink()
    assert b"Password=secret" in out.read_bytes()


def test_cli_start_ini_password_file_not_utf8(tmp_path, clean_env, capsys):
    secret = tmp_path / "pw"
    secret.write_bytes(b"abc\xffdef")
    out = tmp_path / "start.ini"
    clean_env.setenv("MT4_LOGIN", "42")
    clean_env.setenv("MT4_PASSWORD_FILE", str(secret))
    clean_env.setenv("MT4_SERVER", "Demo-Server")
    assert main(["start-ini", "--out", str(out)]) == 2
    err = capsys.readouterr().err
    assert err.strip() == "password file: not UTF-8"
    assert not out.exists()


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
