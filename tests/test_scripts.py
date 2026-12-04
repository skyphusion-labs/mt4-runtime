# SPDX-License-Identifier: Apache-2.0
"""Run the shell hooks against a fake Wine, not grep them for strings."""

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "scripts" / "deploy-expert.sh"

# Stands in for `wine metaeditor.exe /portable /compile:X /log:Y`. It reads
# FAKE_COMPILE to decide what MetaEditor "did", and always exits with the
# inverted code the real one gives, so the script cannot lean on it.
FAKE_WINE = """#!/bin/sh
src=""; log=""
for arg in "$@"; do
  case "$arg" in
    /compile:*) src=$(printf '%s' "${arg#/compile:}" | tr '\\\\' /) ;;
    /log:*) log=$(printf '%s' "${arg#/log:}" | tr '\\\\' /) ;;
  esac
done
printf '%s\\n' "$*" > "$FAKE_ARGS"
case "$FAKE_COMPILE" in
  ok)
    printf 'Result: 0 errors, 0 warnings\\n' | iconv -t utf-16 > "$log"
    printf 'ex4' > "${src%.mq4}.ex4"
    exit 1 ;;
  errors)
    printf 'Result: 2 errors, 0 warnings\\n' > "$log"
    exit 0 ;;
  no-ex4)
    printf 'Result: 0 errors, 0 warnings\\n' > "$log"
    exit 0 ;;
  no-log)
    exit 0 ;;
esac
"""


@pytest.fixture
def prefix(tmp_path):
    install = tmp_path / "prefix" / "drive_c" / "Program Files (x86)" / "MetaTrader 4"
    install.mkdir(parents=True)
    (install / "terminal.exe").write_bytes(b"MZ")
    (install / "metaeditor.exe").write_bytes(b"MZ")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    wine = bin_dir / "wine"
    wine.write_text(FAKE_WINE)
    wine.chmod(0o755)
    src = tmp_path / "src" / "MyExpert.mq4"
    src.parent.mkdir()
    src.write_text("// expert\n")
    return {"root": tmp_path, "install": install, "bin": bin_dir, "src": src}


def run_deploy(prefix, mode, src=None):
    env = dict(os.environ)
    env.update(
        PATH=f"{prefix['bin']}{os.pathsep}{env['PATH']}",
        WINEPREFIX=str(prefix["root"] / "prefix"),
        PYTHONPATH=str(ROOT),
        FAKE_COMPILE=mode,
        FAKE_ARGS=str(prefix["root"] / "args"),
    )
    return subprocess.run(
        ["sh", str(DEPLOY), str(src or prefix["src"])],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_clean_compile_installs_the_ex4(prefix):
    result = run_deploy(prefix, "ok")
    assert result.returncode == 0, result.stderr
    ex4 = prefix["install"] / "MQL4" / "Experts" / "MyExpert.ex4"
    assert result.stdout.strip() == str(ex4)
    assert ex4.read_bytes() == b"ex4"
    args = (prefix["root"] / "args").read_text()
    # Relative paths: MetaEditor splits its command line on the space in
    # "Program Files (x86)".
    assert "/compile:MQL4\\Experts\\MyExpert.mq4" in args
    assert "Program Files" not in args


@pytest.mark.parametrize("mode", ["errors", "no-ex4", "no-log"])
def test_a_failed_compile_fails_whatever_metaeditor_exits(prefix, mode):
    result = run_deploy(prefix, mode)
    assert result.returncode == 1
    assert not (prefix["install"] / "MQL4" / "Experts" / "MyExpert.ex4").exists()


def test_a_stale_ex4_does_not_count(prefix):
    experts = prefix["install"] / "MQL4" / "Experts"
    experts.mkdir(parents=True)
    (experts / "MyExpert.ex4").write_bytes(b"old")
    result = run_deploy(prefix, "no-ex4")
    assert result.returncode == 1
    assert not (experts / "MyExpert.ex4").exists()


def test_missing_source_fails(prefix):
    result = run_deploy(prefix, "ok", src=prefix["root"] / "nope.mq4")
    assert result.returncode == 1
    assert "missing" in result.stderr


def test_a_spaced_name_is_refused_before_metaeditor_runs(prefix, tmp_path):
    spaced = prefix["src"].with_name("My Expert.mq4")
    spaced.write_text("// expert\n")
    result = run_deploy(prefix, "ok", src=spaced)
    assert result.returncode == 1
    assert "space" in result.stderr
    assert not (prefix["root"] / "args").exists()


def _stop_block():
    text = (ROOT / "entrypoint.sh").read_text()
    return text[text.index("# stop-begin") : text.index("# stop-end")]


STUB = """#!/bin/sh
echo "$(basename "$0") $*" >> "$STUB_LOG"
"""


def _stubs(tmp_path):
    bin_dir = tmp_path / "stub-bin"
    bin_dir.mkdir()
    for name in ("wineboot", "wineserver"):
        path = bin_dir / name
        path.write_text(STUB)
        path.chmod(0o755)
    return bin_dir


def test_normal_exit_removes_the_startup_file(tmp_path):
    ini = tmp_path / "start.ini"
    ini.write_text("Password=x\n")
    script = _stop_block() + f'\nini="{ini}"\nexit 1\n'
    result = subprocess.run(["sh", "-c", script], check=False, timeout=10)
    assert result.returncode == 1
    assert not ini.exists()


def _run_stop(tmp_path, sidecar_takes, wait):
    """Run the stop block with a sidecar that needs time to finish its write.

    After the shell exits, SIGKILL whatever is left, as container teardown
    does. Return what the sidecar managed to write and the stub calls.
    """
    ini = tmp_path / "start.ini"
    ini.write_text("Password=x\n")
    log = tmp_path / "stub.log"
    done = tmp_path / "sidecar-finished"
    env = dict(os.environ)
    env.update(
        PATH=f"{_stubs(tmp_path)}{os.pathsep}{env['PATH']}",
        STUB_LOG=str(log),
        MT4_SIDECAR_STOP_WAIT=str(wait),
    )
    sidecar = (
        f'(trap \'sleep {sidecar_takes}; echo ok > "{done}"; exit 0\' TERM; '
        "while :; do sleep 0.1; done) &\n"
    )
    script = (
        _stop_block()
        + f'\nini="{ini}"\n'
        + sidecar
        + "sidecar_pids=$!\n"
        + "sleep 0.3\nkill -TERM $$\nsleep 30 & wait $!\n"
    )
    proc = subprocess.Popen(["sh", "-c", script], env=env, start_new_session=True)
    code = proc.wait(timeout=20)
    try:
        os.killpg(proc.pid, 9)
    except ProcessLookupError:
        pass
    time.sleep(0.3)
    calls = log.read_text().splitlines() if log.exists() else []
    return code, ini.exists(), done.exists(), calls


def test_stop_waits_for_the_sidecar_to_finish(tmp_path):
    code, ini_left, finished, calls = _run_stop(tmp_path, sidecar_takes=1, wait=3)
    assert code == 143
    assert not ini_left
    assert finished, "the sidecar was killed before it finished"
    assert calls == ["wineboot --end-session", "wineserver -k"]


def test_stop_wait_is_bounded(tmp_path):
    start = time.monotonic()
    code, _, finished, _ = _run_stop(tmp_path, sidecar_takes=30, wait=1)
    assert code == 143
    assert not finished
    assert time.monotonic() - start < 8


def _block(name):
    text = (ROOT / "entrypoint.sh").read_text()
    return text[text.index(f"# {name}-begin") : text.index(f"# {name}-end")]


def _checks(env_overrides):
    env = dict(os.environ)
    for key in ("MT4_EXPERT", "MT4_EXPERT_TRADES", "MT4_STARTUP_FILE_TTL", "MT4_SIDECAR"):
        env.pop(key, None)
    env.update(env_overrides)
    return subprocess.run(
        ["sh", "-c", "set -eu\n" + _block("checks") + "\nexit 0\n"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_trading_without_an_expert_refuses():
    result = _checks({"MT4_EXPERT_TRADES": "1"})
    assert result.returncode == 2
    assert "needs an Expert" in result.stderr
    assert _checks({"MT4_EXPERT_TRADES": "1", "MT4_EXPERT": "MyExpert"}).returncode == 0


@pytest.mark.parametrize(
    "ttl", ["0", "5", "abc", "1.5", "-60", "60s", "3601", "99999", "1" * 20]
)
def test_a_bad_startup_file_ttl_refuses(ttl):
    result = _checks({"MT4_STARTUP_FILE_TTL": ttl})
    assert result.returncode == 2
    assert "MT4_STARTUP_FILE_TTL" in result.stderr


def test_a_good_ttl_passes():
    assert _checks({}).returncode == 0
    assert _checks({"MT4_STARTUP_FILE_TTL": "120"}).returncode == 0
    assert _checks({"MT4_STARTUP_FILE_TTL": "10"}).returncode == 0
    assert _checks({"MT4_STARTUP_FILE_TTL": "3600"}).returncode == 0
    # Empty is unset: the default of 60.
    assert _checks({"MT4_STARTUP_FILE_TTL": ""}).returncode == 0


def test_every_sidecar_in_a_list_is_checked(tmp_path):
    good = []
    for name in ("one", "two"):
        path = tmp_path / name
        path.write_text("#!/bin/sh\n")
        path.chmod(0o755)
        good.append(str(path))
    assert _checks({"MT4_SIDECAR": ":".join(good)}).returncode == 0
    result = _checks({"MT4_SIDECAR": f"{good[0]}:{tmp_path / 'missing'}"})
    assert result.returncode == 2
    assert "missing is not an executable" in result.stderr
    for bad in (f"{good[0]}::{good[1]}", f":{good[0]}", f"{good[0]}:"):
        result = _checks({"MT4_SIDECAR": bad})
        assert result.returncode == 2, bad
        assert "empty entry" in result.stderr
    # A glob character is a name, not a pattern.
    assert _checks({"MT4_SIDECAR": str(tmp_path / "*")}).returncode == 2


@pytest.mark.parametrize("name", ["ls", "./ls", "bin/ls"])
def test_a_sidecar_must_be_an_absolute_path(tmp_path, monkeypatch, name):
    # An executable ./ls here would pass a file check and then run /bin/ls.
    local = tmp_path / "ls"
    local.write_text("#!/bin/sh\n")
    local.chmod(0o755)
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "ls").write_text("#!/bin/sh\n")
    (tmp_path / "bin" / "ls").chmod(0o755)
    monkeypatch.chdir(tmp_path)
    result = _checks({"MT4_SIDECAR": name})
    assert result.returncode == 2
    assert "not an absolute path" in result.stderr


def test_a_stop_with_ifs_still_set_to_colon_stops_every_sidecar(tmp_path):
    log = tmp_path / "stub.log"
    env = dict(os.environ)
    env.update(PATH=f"{_stubs(tmp_path)}{os.pathsep}{env['PATH']}", STUB_LOG=str(log))
    marks = [tmp_path / f"got-term-{i}" for i in (1, 2)]
    starts = "".join(
        f'(trap \'echo x > "{m}"; exit 0\' TERM; while :; do sleep 0.1; done) &\n'
        'sidecar_pids="$sidecar_pids $!"\n'
        for m in marks
    )
    script = (
        'ini="/nonexistent"\nsidecar_pids=""\n'
        + _stop_block()
        + starts
        + "sleep 0.3\nIFS=:\nstop\nsleep 0.5\n"
    )
    proc = subprocess.Popen(["sh", "-c", script], env=env, start_new_session=True)
    proc.wait(timeout=20)
    try:
        os.killpg(proc.pid, 9)
    except ProcessLookupError:
        pass
    assert all(m.exists() for m in marks)


def test_a_sidecar_that_is_not_executable_refuses_before_the_terminal(tmp_path):
    plain = tmp_path / "sidecar.sh"
    plain.write_text("#!/bin/sh\n")
    result = _checks({"MT4_SIDECAR": str(plain)})
    assert result.returncode == 2
    assert "not an executable" in result.stderr
    assert _checks({"MT4_SIDECAR": str(tmp_path / "missing")}).returncode == 2
    # A directory is searchable, so -x alone would pass it.
    folder = tmp_path / "sidecar.d"
    folder.mkdir()
    assert _checks({"MT4_SIDECAR": str(folder)}).returncode == 2
    plain.chmod(0o755)
    assert _checks({"MT4_SIDECAR": str(plain)}).returncode == 0


@pytest.mark.parametrize("winepath", ["exit 1", "exit 0"])
def test_a_failed_winepath_stops_before_the_terminal(tmp_path, winepath):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "winepath").write_text(f"#!/bin/sh\n{winepath}\n")
    (bin_dir / "winepath").chmod(0o755)
    env = dict(os.environ)
    env.update(PATH=f"{bin_dir}{os.pathsep}{env['PATH']}", PYTHONPATH=str(ROOT))
    for key in ("MT4_EXPERT", "MT4_EXPERT_TRADES", "MT4_LOGIN", "MT4_PASSWORD", "MT4_SERVER"):
        env.pop(key, None)
    ini = tmp_path / "start.ini"
    script = f'set -eu\nini="{ini}"\n' + _block("ini") + "\necho TERMINAL-WOULD-START\n"
    result = subprocess.run(["sh", "-c", script], env=env, capture_output=True, text=True, check=False)
    assert result.returncode != 0
    assert "TERMINAL-WOULD-START" not in result.stdout
    # The file was still written, with Experts off, before winepath ran.
    assert "ExpertsTrades=false" in ini.read_text()


# The tail of the entrypoint, from the checks to the end, against stub
# Wine tools: what the terminal and the sidecar are given, and what runs
# when the terminal exits on its own.
TAIL_WINE = """#!/bin/sh
{
  echo "args $*"
  echo "password ${MT4_PASSWORD-UNSET}"
} >> "$TAIL_LOG"
sleep 0.5
"""
TAIL_SIDECAR = """#!/bin/sh
echo "sidecar password ${MT4_PASSWORD-UNSET}" >> "$TAIL_LOG"
trap 'exit 0' TERM
while :; do sleep 0.1; done
"""


TAIL_QUITTER = """#!/bin/sh
echo "quitter started" >> "$TAIL_LOG"
sleep 0.2
exit 3
"""
TAIL_STAYER = """#!/bin/sh
echo "stayer common $MT4_COMMON_FILES" >> "$TAIL_LOG"
trap 'echo "stayer got TERM" >> "$TAIL_LOG"; exit 0' TERM
while :; do sleep 0.1; done
"""


def _run_tail(tmp_path, extra_env):
    text = (ROOT / "entrypoint.sh").read_text()
    tail = text[text.index("# checks-begin") :]
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    tail = tail.replace("/var/run/mt4", str(run_dir))
    tail = tail.replace("ini=/dev/shm/mt4-start.ini", f'ini="{tmp_path}/start.ini"')
    bin_dir = _stubs(tmp_path)
    wine_body = extra_env.pop("TAIL_WINE_BODY", TAIL_WINE)
    for name, body in (("wine", wine_body), ("winepath", '#!/bin/sh\necho "Z:$2"\n')):
        (bin_dir / name).write_text(body)
        (bin_dir / name).chmod(0o755)
    sidecar = tmp_path / "sidecar"
    sidecar.write_text(TAIL_SIDECAR)
    sidecar.chmod(0o755)
    home = tmp_path / "home"
    (home / "log").mkdir(parents=True)
    log = tmp_path / "tail.log"
    env = dict(os.environ)
    for key in list(env):
        if key.startswith("MT4_"):
            del env[key]
    env.update(
        PATH=f"{bin_dir}{os.pathsep}{env['PATH']}",
        PYTHONPATH=str(ROOT),
        HOME=str(home),
        WINEPREFIX=str(tmp_path / "prefix"),
        STUB_LOG=str(log),
        TAIL_LOG=str(log),
        MT4_SIDECAR=str(sidecar),
        MT4_SIDECAR_STOP_WAIT="1",
    )
    env.update(extra_env)
    script = 'set -eu\nterminal="C:/terminal.exe"\n' + tail
    # The TTL timer and the sidecar outlive the shell, as the container's
    # teardown would not let them: files, not pipes, then kill the group.
    out, err = tmp_path / "out", tmp_path / "err"
    with out.open("w") as o, err.open("w") as e:
        proc = subprocess.Popen(
            ["sh", "-c", script], env=env, stdout=o, stderr=e, start_new_session=True
        )
        code = proc.wait(timeout=30)
    try:
        os.killpg(proc.pid, 9)
    except ProcessLookupError:
        pass
    result = subprocess.CompletedProcess(proc.args, code, out.read_text(), err.read_text())
    return result, log.read_text().splitlines()


def test_the_password_is_unset_before_the_terminal_and_the_sidecar(tmp_path):
    result, calls = _run_tail(
        tmp_path, {"MT4_LOGIN": "123", "MT4_PASSWORD": "secret", "MT4_SERVER": "Demo"}
    )
    assert result.returncode == 1, result.stderr
    assert "password UNSET" in calls
    assert "sidecar password UNSET" in calls
    assert not any("secret" in call for call in calls)
    assert not (tmp_path / "start.ini").exists()


def test_a_terminal_that_exits_runs_the_stop(tmp_path):
    result, calls = _run_tail(tmp_path, {})
    assert result.returncode == 1
    assert "terminal exited" in result.stderr
    assert "wineboot --end-session" in calls
    assert calls[-1] == "wineserver -k"


def test_several_sidecars_start_and_one_exiting_stops_the_rest(tmp_path):
    paths = []
    for name, body in (("stayer", TAIL_STAYER), ("quitter", TAIL_QUITTER)):
        path = tmp_path / name
        path.write_text(body)
        path.chmod(0o755)
        paths.append(str(path))
    # The terminal stub must outlive the quitter.
    wine = TAIL_WINE.replace("sleep 0.5", "sleep 20")
    result, calls = _run_tail(
        tmp_path, {"MT4_SIDECAR": ":".join(paths), "TAIL_WINE_BODY": wine}
    )
    assert result.returncode == 1, result.stderr
    assert "sidecar exited" in result.stderr
    assert "quitter started" in calls
    assert any(c.startswith("stayer common ") and c.endswith("/Common/Files") for c in calls)
    assert "stayer got TERM" in calls
    assert "wineboot --end-session" in calls
    assert calls[-1] == "wineserver -k"
    pids = (tmp_path / "run" / "sidecar.pid").read_text().split()
    assert len(pids) == 2


ORIGIN = "https://terminal.example.com"
VIEW_ORIGIN = "https://terminal-view.example.com"


def _vnc_check(value, control=ORIGIN, view=VIEW_ORIGIN, legacy=None):
    env = dict(os.environ)
    for key in ("MT4_VNC", "MT4_VNC_ORIGIN", "MT4_VNC_ORIGIN_CONTROL", "MT4_VNC_ORIGIN_VIEW"):
        env.pop(key, None)
    if value is not None:
        env["MT4_VNC"] = value
    if control is not None:
        env["MT4_VNC_ORIGIN_CONTROL"] = control
    if view is not None:
        env["MT4_VNC_ORIGIN_VIEW"] = view
    if legacy is not None:
        env["MT4_VNC_ORIGIN"] = legacy
    return subprocess.run(
        ["sh", "-c", "set -eu\n" + _block("vnc-check") + "\nexit 0\n"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize("value", [None, "", "off", "control", "view", "both"])
def test_vnc_modes_pass(value):
    assert _vnc_check(value).returncode == 0


@pytest.mark.parametrize("value", ["on", "1", "Both", "control,view"])
def test_a_bad_vnc_mode_refuses(value):
    result = _vnc_check(value)
    assert result.returncode == 2
    assert "MT4_VNC" in result.stderr


@pytest.mark.parametrize(
    "mode, missing",
    [
        ("control", "MT4_VNC_ORIGIN_CONTROL"),
        ("view", "MT4_VNC_ORIGIN_VIEW"),
        ("both", "MT4_VNC_ORIGIN_CONTROL"),
        ("both", "MT4_VNC_ORIGIN_VIEW"),
    ],
)
@pytest.mark.parametrize("empty", [None, "", "   ", "\t", "\n", " \t\n "])
def test_each_viewer_needs_its_own_origin(mode, missing, empty):
    kwargs = {"control": ORIGIN, "view": VIEW_ORIGIN}
    kwargs["control" if missing.endswith("CONTROL") else "view"] = empty
    result = _vnc_check(mode, **kwargs)
    assert result.returncode == 2
    assert missing in result.stderr


def test_a_viewer_needs_only_its_own_origin():
    assert _vnc_check("control", view=None).returncode == 0
    assert _vnc_check("view", control=None).returncode == 0


def test_off_needs_no_origin():
    assert _vnc_check("off", control=None, view=None).returncode == 0


def test_the_single_origin_variable_is_refused_by_name():
    result = _vnc_check("control", legacy=ORIGIN)
    assert result.returncode == 2
    assert "MT4_VNC_ORIGIN_CONTROL" in result.stderr
    assert _vnc_check("off", legacy=ORIGIN).returncode == 2


@pytest.mark.parametrize(
    "origin",
    [
        "https://terminal.example.com",
        "https://terminal.example.com:8443",
        "https://terminal.example.com:1",
        "https://terminal.example.com:65535",
        "https://a.example.com https://b.example.com",
        "https://localhost:6080",
    ],
)
def test_good_origins_pass(origin):
    assert _vnc_check("control", control=origin).returncode == 0
    assert _vnc_check("view", view=origin).returncode == 0


@pytest.mark.parametrize(
    "origin",
    [
        "http://terminal.example.com",
        "terminal.example.com",
        "https://",
        "https://terminal.example.com/",
        "https://terminal.example.com/vnc.html",
        "https://user@terminal.example.com",
        "https://terminal.example.com:",
        "https://:8443",
        "https://a:1:2",
        "https://*",
        "https://ok.example.com http://bad.example.com",
        # A browser sends none of these, so ExpectOrigin would 403 every time.
        "https://terminal.example.com:443",
        "https://terminal.example.com:abc",
        "https://terminal.example.com:0",
        "https://terminal.example.com:08443",
        "https://terminal.example.com:65536",
        "https://terminal.example.com:999999",
        "https://Terminal.example.com",
        "https://.example.com",
        "https://terminal.example.com.",
        "https://a..example.com",
        "https://-a.example.com",
    ],
)
@pytest.mark.parametrize("which", ["control", "view"])
def test_bad_origins_refuse(origin, which):
    result = _vnc_check(which, **{which: origin})
    assert result.returncode == 2
    assert "is not https://host" in result.stderr


VNC_STUB = """#!/bin/sh
echo "$(basename "$0") $*" >> "$STUB_LOG"
sleep 30
"""


@pytest.mark.parametrize(
    "mode, expected",
    [
        ("off", []),
        ("control", ["control"]),
        ("view", ["view"]),
        ("both", ["control", "view"]),
    ],
)
def test_vnc_starts_the_viewers_asked_for_on_loopback(tmp_path, mode, expected):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "vnc-stale.pid").write_text("1\n")
    block = _block("vnc").replace("/var/run/mt4", str(run_dir))
    vncdir = run_dir / "vnc"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("x11vnc", "websockify"):
        (bin_dir / name).write_text(VNC_STUB)
        (bin_dir / name).chmod(0o755)
    home = tmp_path / "home"
    (home / "log").mkdir(parents=True)
    log = tmp_path / "stub.log"
    env = dict(os.environ)
    env.update(
        PATH=f"{bin_dir}{os.pathsep}{env['PATH']}",
        HOME=str(home),
        DISPLAY=":99",
        XAUTHORITY=str(tmp_path / "cookie"),
        MT4_VNC=mode,
        MT4_VNC_ORIGIN_CONTROL=f"{ORIGIN} https://other.example.com",
        MT4_VNC_ORIGIN_VIEW=VIEW_ORIGIN,
        STUB_LOG=str(log),
    )
    proc = subprocess.Popen(
        ["sh", "-c", "set -eu\n" + block + "\nsleep 1\n"],
        env=env,
        start_new_session=True,
    )
    assert proc.wait(timeout=10) == 0
    try:
        os.killpg(proc.pid, 9)
    except ProcessLookupError:
        pass
    pids = sorted(p.name for p in run_dir.glob("vnc-*.pid"))
    assert pids == [f"vnc-{name}.pid" for name in expected]
    for name in expected:
        # The viewer's two processes, not the loop.
        assert len((run_dir / f"vnc-{name}.pid").read_text().split()) == 2
    calls = log.read_text().splitlines() if log.exists() else []
    vnc = sorted(c for c in calls if c.startswith("x11vnc "))
    web = sorted(c for c in calls if c.startswith("websockify "))
    assert len(vnc) == len(expected) and len(web) == len(expected)
    for call in vnc:
        assert "-display :99" in call
        assert f"-auth {tmp_path / 'cookie'}" in call
        # No -nopw and no TCP port: a unix socket and a password file.
        assert "-nopw" not in call.split()
        # No TCP listener of any family. -localhost is not used: it only
        # shapes a TCP listener, and a unix peer must not meet an allow list.
        assert "-rfbport 0" in call and "-rfbportv6 -1" in call and "-noipv6" in call.split()
        assert "-localhost" not in call.split()
        assert "-passwdfile" in call
    base = "websockify --web /opt/novnc --auth-plugin ExpectOrigin --auth-source "
    control_cmd = (
        f"{base}{ORIGIN} https://other.example.com "
        f"--unix-target {vncdir}/control.sock 127.0.0.1:6080"
    )
    view_cmd = f"{base}{VIEW_ORIGIN} --unix-target {vncdir}/view.sock 127.0.0.1:6081"
    for call in web:
        assert call in (control_cmd, view_cmd)
    if "control" in expected:
        assert any(
            f"-unixsock {vncdir}/control.sock" in c and "-viewonly" not in c and "-nosel" not in c
            for c in vnc
        )
        # The control socket never takes the view page's origin.
        assert control_cmd in web
        assert VIEW_ORIGIN not in control_cmd
    if "view" in expected:
        assert any(
            c.endswith("-viewonly -nosel") and f"-unixsock {vncdir}/view.sock" in c for c in vnc
        )
        assert view_cmd in web
    # Each viewer has its own 8 character password, readable by the owner only.
    if expected:
        assert vncdir.stat().st_mode & 0o777 == 0o700
    else:
        assert not vncdir.exists()
    for name in expected:
        pw = vncdir / f"{name}.password"
        assert pw.stat().st_mode & 0o777 == 0o600
        secret = pw.read_text()
        assert len(secret) == 8 and secret.isalnum()
        # The password is in no command line.
        assert secret not in "\n".join(calls)
    if len(expected) == 2:
        assert (vncdir / "control.password").read_text() != (vncdir / "view.password").read_text()


def test_root_hands_over_as_trader(tmp_path):
    text = (ROOT / "entrypoint.sh").read_text()
    block = text[text.index("# root-begin") : text.index("# root-end")]
    block = block.replace("/var/run/mt4", str(tmp_path / "run"))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stubs = {
        "id": "#!/bin/sh\necho 0\n",
        "chown": "#!/bin/sh\nexit 0\n",
        "runuser": '#!/bin/sh\necho "USER=$USER LOGNAME=$LOGNAME $*"\n',
    }
    for name, body in stubs.items():
        (bin_dir / name).write_text(body)
        (bin_dir / name).chmod(0o755)
    env = dict(os.environ)
    env.update(
        PATH=f"{bin_dir}{os.pathsep}{env['PATH']}",
        USER="root",
        LOGNAME="root",
        HOME=str(tmp_path / "home"),
        WINEPREFIX=str(tmp_path / "prefix"),
    )
    result = subprocess.run(
        ["sh", "-c", "set -eu\n" + block + "\necho NOT-HANDED-OVER\n"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("USER=trader LOGNAME=trader ")
    assert "-u trader" in result.stdout
    assert "NOT-HANDED-OVER" not in result.stdout


def _check(tmp_path, script, vnc_pids):
    run_dir = tmp_path / "run"
    run_dir.mkdir(parents=True)
    (run_dir / "xvfb.pid").write_text(f"{os.getpid()}\n")
    if vnc_pids is not None:
        (run_dir / "vnc-control.pid").write_text(vnc_pids)
    text = (ROOT / "scripts" / script).read_text()
    text = text.replace("/var/run/mt4", str(run_dir))
    return subprocess.run(["sh", "-c", text], capture_output=True, text=True, check=False)


def test_viewercheck_checks_the_viewer_processes(tmp_path):
    dead = subprocess.Popen(["true"])
    dead.wait()
    live = os.getpid()
    assert _check(tmp_path / "a", "viewercheck.sh", None).returncode == 0
    assert _check(tmp_path / "b", "viewercheck.sh", f"{live} {live}\n").returncode == 0
    # One of the two down (websockify here) is unhealthy.
    result = _check(tmp_path / "c", "viewercheck.sh", f"{live} {dead.pid}\n")
    assert result.returncode == 1
    assert "vnc-control is down" in result.stderr


def test_a_down_viewer_does_not_fail_the_container_healthcheck(tmp_path):
    dead = subprocess.Popen(["true"])
    dead.wait()
    assert _check(tmp_path, "healthcheck.sh", f"{dead.pid} {dead.pid}\n").returncode == 0


def test_a_viewer_that_keeps_failing_backs_off_and_caps_its_log(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    block = _block("vnc").replace("/var/run/mt4", str(run_dir))
    vncdir = run_dir / "vnc"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "x11vnc").write_text("#!/bin/sh\nexit 1\n")
    (bin_dir / "websockify").write_text("#!/bin/sh\nsleep 30\n")
    for name in ("x11vnc", "websockify"):
        (bin_dir / name).chmod(0o755)
    home = tmp_path / "home"
    (home / "log").mkdir(parents=True)
    big = home / "log" / "x11vnc-control.log"
    big.write_bytes(b"x" * (1048576 + 1))
    env = dict(os.environ)
    env.update(
        PATH=f"{bin_dir}{os.pathsep}{env['PATH']}",
        HOME=str(home),
        DISPLAY=":99",
        MT4_VNC="control",
        MT4_VNC_ORIGIN_CONTROL=ORIGIN,
    )
    proc = subprocess.Popen(
        ["sh", "-c", "set -eu\n" + block + "\nsleep 9\n"], env=env, start_new_session=True
    )
    assert proc.wait(timeout=20) == 0
    try:
        os.killpg(proc.pid, 9)
    except ProcessLookupError:
        pass
    restarts = (home / "log" / "vnc.log").read_text().splitlines()
    assert restarts[:2] == ["viewer control restarting in 2s", "viewer control restarting in 4s"]
    # 2 + 4 seconds of waiting in 9: three starts at most, not four or more.
    assert len(restarts) <= 3
    assert big.stat().st_size < 1048576


def _xlock_run(tmp_path, lock_text, fake_xvfb=False):
    xtmp = tmp_path / "xtmp"
    (xtmp / ".X11-unix").mkdir(parents=True)
    lock = xtmp / ".X99-lock"
    sock = xtmp / ".X11-unix" / "X99"
    sock.write_text("")
    proc = None
    if fake_xvfb:
        fake = tmp_path / "Xvfb"
        # Linux names a script's process after the script, so this one
        # reads as an Xvfb to ps.
        fake.write_text("#!/bin/sh\nsleep 30 &\nwait\n")
        fake.chmod(0o755)
        proc = subprocess.Popen([str(fake), "30"])
        lock_text = f"{proc.pid:>10}\n"
    lock.write_text(lock_text)
    env = dict(os.environ, DISPLAY=":99", MT4_XTMP=str(xtmp))
    try:
        result = subprocess.run(
            ["sh", "-c", "set -eu\n" + _block("xlock") + "\nexit 0\n"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
    finally:
        if proc:
            proc.kill()
            proc.wait()
    return result, lock, sock


def test_a_stale_x_lock_and_socket_are_removed(tmp_path):
    result, lock, sock = _xlock_run(tmp_path, "    999999\n")
    assert result.returncode == 0, result.stderr
    assert not lock.exists()
    assert not sock.exists()


def test_a_lock_whose_pid_is_another_process_is_removed(tmp_path):
    # The pid exists but is not an Xvfb: the new pid namespace reused it.
    result, lock, sock = _xlock_run(tmp_path, f"{os.getpid():>10}\n")
    assert result.returncode == 0, result.stderr
    assert not lock.exists()
    assert not sock.exists()


@pytest.mark.parametrize("text", ["", "garbage\n", "-1\n"])
def test_an_unreadable_lock_is_removed(tmp_path, text):
    result, lock, sock = _xlock_run(tmp_path, text)
    assert result.returncode == 0, result.stderr
    assert not lock.exists()
    assert not sock.exists()


@pytest.mark.skipif(sys.platform != "linux", reason="ps names a script by its interpreter off Linux")
def test_a_live_xvfb_keeps_its_lock_and_socket(tmp_path):
    result, lock, sock = _xlock_run(tmp_path, "", fake_xvfb=True)
    assert result.returncode == 0, result.stderr
    assert lock.exists()
    assert sock.exists()


def test_the_xlock_block_runs_before_xvfb_starts():
    text = (ROOT / "entrypoint.sh").read_text()
    assert text.index("# xlock-end") < text.index('Xvfb "$DISPLAY"')


def test_xauth_block_makes_a_private_cookie(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    # Stands in for xauth: keeps its stdin and its arguments apart.
    (bin_dir / "xauth").write_text(
        '#!/bin/sh\n'
        'case "$*" in *" list") echo "host:99 MIT-MAGIC-COOKIE-1 00"; exit 0 ;; esac\n'
        'cat > "$STUB_IN"\nprintf "%s\\n" "$*" > "$STUB_ARGS"\n'
    )
    (bin_dir / "xauth").chmod(0o755)
    env = dict(os.environ)
    env.update(
        PATH=f"{bin_dir}{os.pathsep}{env['PATH']}",
        HOME=str(home),
        DISPLAY=":99",
        STUB_IN=str(tmp_path / "in"),
        STUB_ARGS=str(tmp_path / "args"),
    )
    env.pop("XAUTHORITY", None)
    script = "set -eu\n" + _block("xauth") + '\nprintf "%s" "$XAUTHORITY"\n'
    result = subprocess.run(["sh", "-c", script], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    cookie_file = home / ".Xauthority"
    assert result.stdout == str(cookie_file)
    assert cookie_file.stat().st_mode & 0o777 == 0o600
    line = (tmp_path / "in").read_text().split()
    assert line[:3] == ["add", ":99", "."] and len(line[3]) == 32
    # The cookie is on stdin, never in the arguments.
    assert line[3] not in (tmp_path / "args").read_text()


def test_xvfb_takes_the_cookie_and_stays_off_tcp():
    text = (ROOT / "entrypoint.sh").read_text()
    assert text.index("# xauth-end") < text.index('Xvfb "$DISPLAY"')
    start = text.index('Xvfb "$DISPLAY"')
    line = text[start : text.index("\n", start)]
    assert '-auth "$XAUTHORITY"' in line and "-nolisten tcp" in line
    # The viewers never run without a password.
    viewers = text[text.index("# vnc-begin") : text.index("# vnc-end")]
    assert "-nopw" not in viewers.replace("is -nopw", "")


def test_an_empty_cookie_file_stops_the_start(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    # An xauth that writes nothing and lists nothing.
    (bin_dir / "xauth").write_text("#!/bin/sh\ncat >/dev/null 2>&1 || true\nexit 0\n")
    (bin_dir / "xauth").chmod(0o755)
    env = dict(os.environ, PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}", HOME=str(home), DISPLAY=":99")
    env.pop("XAUTHORITY", None)
    script = "set -eu\n" + _block("xauth") + "\necho STARTED\n"
    result = subprocess.run(["sh", "-c", script], env=env, capture_output=True, text=True)
    assert result.returncode == 1
    assert "STARTED" not in result.stdout
    assert "no entry" in result.stderr


def test_a_stale_viewer_folder_goes_even_with_the_viewers_off(tmp_path):
    run_dir = tmp_path / "run"
    (run_dir / "vnc").mkdir(parents=True)
    (run_dir / "vnc" / "control.password").write_text("old")
    block = _block("vnc").replace("/var/run/mt4", str(run_dir))
    env = dict(os.environ, HOME=str(tmp_path), DISPLAY=":99", MT4_VNC="off")
    result = subprocess.run(["sh", "-c", "set -eu\n" + block], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert not (run_dir / "vnc").exists()
