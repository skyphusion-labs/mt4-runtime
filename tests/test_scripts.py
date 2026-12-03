# SPDX-License-Identifier: Apache-2.0
"""Run the shell hooks against a fake Wine, not grep them for strings."""

import os
import subprocess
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
        + "sidecar_pid=$!\n"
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


def test_trading_without_an_expert_refuses(tmp_path):
    text = (ROOT / "entrypoint.sh").read_text()
    block = text[text.index("# trades-begin") : text.index("# trades-end")]
    env = dict(os.environ)
    env.pop("MT4_EXPERT", None)
    env["MT4_EXPERT_TRADES"] = "1"
    result = subprocess.run(["sh", "-c", block + "\nexit 0\n"], env=env, capture_output=True, text=True, check=False)
    assert result.returncode == 2
    assert "needs an Expert" in result.stderr
    env["MT4_EXPERT"] = "MyExpert"
    assert subprocess.run(["sh", "-c", block + "\nexit 0\n"], env=env, check=False).returncode == 0
