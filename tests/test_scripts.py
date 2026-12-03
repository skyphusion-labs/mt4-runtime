# SPDX-License-Identifier: Apache-2.0
"""Run the shell hooks against a fake Wine, not grep them for strings."""

import os
import subprocess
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


def test_entrypoint_trap_removes_the_startup_file(tmp_path):
    """The trap lines from entrypoint.sh, run as written, on each exit path."""
    entry = (ROOT / "entrypoint.sh").read_text().splitlines()
    traps = [line for line in entry if line.startswith("trap ")]
    assert len(traps) == 2
    assert any(line.startswith("ini=/dev/shm/") for line in entry)
    for ending, code in (("exit 1", 1), ("kill -TERM $$; sleep 5", 143)):
        ini = tmp_path / f"start-{code}.ini"
        ini.write_text("Password=x\n")
        script = f'ini="{ini}"\n' + "\n".join(traps) + f"\n{ending}\n"
        result = subprocess.run(["sh", "-c", script], check=False, timeout=10)
        assert result.returncode == code
        assert not ini.exists()
