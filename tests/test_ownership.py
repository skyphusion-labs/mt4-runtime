# SPDX-License-Identifier: Apache-2.0
"""Root runs the entrypoint and the healthcheck, so nothing root executes
may be handed to trader. Read the Dockerfile and entrypoint, not grep a
guess: join continuations, split commands, and look at each one."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN_BY_ROOT = ("/opt/mt4-runtime", "/usr/local/bin", "/usr/bin/tini", "/opt/novnc")


def commands(path: Path):
    text = path.read_text().replace("\\\n", " ")
    for line in text.splitlines():
        line = line.split("#", 1)[0] if line.lstrip().startswith("#") else line
        for part in re.split(r"&&|;|\|\|", line):
            yield part.strip()


def trader_handoffs(path: Path):
    bad = []
    for cmd in commands(path):
        grants = re.search(r"\bchown\b", cmd) or re.search(r"--chown=\S*trader", cmd)
        if not grants or "trader" not in cmd:
            continue
        if any(p in cmd for p in RUN_BY_ROOT):
            bad.append(cmd)
    return bad


def test_dockerfile_does_not_hand_root_paths_to_trader():
    assert trader_handoffs(ROOT / "Dockerfile") == []


def test_entrypoint_does_not_hand_root_paths_to_trader():
    assert trader_handoffs(ROOT / "entrypoint.sh") == []


def test_dockerfile_sets_root_ownership_of_opt():
    text = (ROOT / "Dockerfile").read_text().replace("\\\n", " ")
    assert "chown -R root:root /opt/mt4-runtime" in text
    assert "find /opt/mt4-runtime -type f -exec chmod 0644" in text


def test_checker_catches_a_handoff(tmp_path):
    for body in (
        "RUN chown -R trader:trader /home/trader /opt/mt4-runtime\n",
        "RUN a \\\n && chown trader /opt/mt4-runtime/scripts\n",
        "COPY --chown=trader:trader scripts/ /opt/mt4-runtime/scripts/\n",
    ):
        f = tmp_path / "Dockerfile"
        f.write_text(body)
        assert trader_handoffs(f), body
    f.write_text("RUN chown -R trader:trader /home/trader /var/run/mt4\n")
    assert trader_handoffs(f) == []
