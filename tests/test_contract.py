# SPDX-License-Identifier: Apache-2.0
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

SHELLS = (
    "entrypoint.sh",
    "scripts/install-mt4.sh",
    "scripts/healthcheck.sh",
    "scripts/viewercheck.sh",
    "scripts/smoke.sh",
    "scripts/deploy-expert.sh",
    "infra/azure/up.sh",
    "infra/azure/down.sh",
    "infra/azure/probe.sh",
    "infra/azure/run-probe.sh",
)


def test_shell_syntax():
    for rel in SHELLS:
        subprocess.run(["sh", "-n", str(ROOT / rel)], check=True)


def test_version_is_one_string():
    version = (ROOT / "VERSION").read_text().strip()
    assert version.count(".") == 2
    pyproject = (ROOT / "pyproject.toml").read_text()
    dockerfile = (ROOT / "Dockerfile").read_text()
    changelog = (ROOT / "CHANGELOG.md").read_text()
    assert f'version = "{version}"' in pyproject
    assert f"ARG VERSION={version}" in dockerfile
    assert f"## {version}" in changelog


def test_image_does_not_vendor_the_terminal():
    dockerfile = (ROOT / "Dockerfile").read_text().lower()
    assert "winehq-stable" in dockerfile
    assert "cloudflared" in dockerfile
    assert "xdotool" in dockerfile
    assert "10.0.0.0~noble-1" in dockerfile
    assert "openbox" in dockerfile
    for required in ("python3.12", "python3.12-venv", "python3-pip", "git"):
        assert required in dockerfile
    for banned in ("mt4oldsetup", "mt4setup.exe", "terminal.exe", "mql5.com"):
        assert banned not in dockerfile


def test_cloudflared_pin_is_a_sha256():
    dockerfile = (ROOT / "Dockerfile").read_text()
    assert "ARG CLOUDFLARED_VERSION=2026.10.7" in dockerfile
    assert (
        "ARG CLOUDFLARED_SHA256="
        "1f99fb518b83dec2ba8d870a7cc991d82a77e6196295a3d2754ba17ab9f91872"
    ) in dockerfile


def test_novnc_is_pinned_to_a_commit_and_the_viewer_is_installed():
    dockerfile = (ROOT / "Dockerfile").read_text()
    assert "ARG NOVNC_VERSION=v1.6.0" in dockerfile
    assert "ARG NOVNC_COMMIT=a8dfd6a3ea3c74244f5ebdaa5a7f1023007a7820" in dockerfile
    assert 'test "$(git -C /tmp/novnc rev-parse HEAD)" = "${NOVNC_COMMIT}"' in dockerfile
    for package in ("x11vnc", "python3-websockify"):
        assert package in dockerfile
    # The node toolchain the distro novnc package pulls in is not wanted.
    assert "nodejs" not in dockerfile
    # The socket stays on the page's own origin; licence texts ship.
    assert '{"host": "", "port": "", "path": "websockify"' in dockerfile
    assert "/opt/novnc/mandatory.json" in dockerfile
    assert "cp /tmp/novnc/docs/LICENSE.* /opt/novnc/docs/" in dockerfile


def test_seccomp_profile_allows_what_wine_needs():
    import json

    compose = (ROOT / "docker-compose.yml").read_text()
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
    assert "seccomp/wine.json" in compose
    assert "seccomp=seccomp/wine.json" in workflow
    assert "unconfined" not in compose
    assert "unconfined" not in workflow
    profile = json.loads((ROOT / "seccomp" / "wine.json").read_text())
    assert profile["defaultAction"] == "SCMP_ACT_ERRNO"
    clone3 = [item for item in profile["syscalls"] if item.get("names") == ["clone3"]]
    assert clone3 and clone3[0]["action"] == "SCMP_ACT_ALLOW"
    assert "errnoRet" not in clone3[0]
    af_alg = [
        item
        for item in profile["syscalls"]
        if item.get("names") == ["socket"]
        and any(arg.get("value") == 38 for arg in item.get("args") or [])
    ]
    assert af_alg and af_alg[0]["action"] == "SCMP_ACT_ALLOW"


def test_default_installer_sha256_is_pinned():
    policy = (ROOT / "mt4runtime" / "policy.py").read_text()
    script = (ROOT / "scripts" / "install-mt4.sh").read_text()
    pin = "19b1a0dbe21a3cc5e38957105a869153fd29a677c1f992303dd96eb2ad18eabd"
    assert pin in policy
    assert "sha256sum" in script
    assert "verify-sha" in script


def test_install_does_not_use_inno_silent_flags():
    text = (ROOT / "scripts" / "install-mt4.sh").read_text()
    assert "VERYSILENT" not in text
    assert "timeout 90 wineboot" in text
    assert "xdotool" in text


def test_entrypoint_does_not_print_the_tunnel_token():
    text = (ROOT / "entrypoint.sh").read_text()
    assert "unset CLOUDFLARE_TUNNEL_TOKEN" in text
    assert 'echo "$CLOUDFLARE_TUNNEL_TOKEN"' not in text
    assert "echo $CLOUDFLARE_TUNNEL_TOKEN" not in text
    assert "printenv" not in text


def test_azure_vm_has_no_public_ip_and_no_ssh_rule():
    bicep = (ROOT / "infra" / "azure" / "main.bicep").read_text()
    assert "publicIPAddresses" not in bicep
    assert "destinationPortRange" not in bicep
    assert "Standard_B2ms" in bicep
    assert "disablePasswordAuthentication: true" in bicep


def test_no_secret_markers_or_dashes():
    needles = (
        "gh" + "p_",
        "github_" + "pat_",
        "BEGIN OPENSSH " + "PRIVATE KEY",
        "BEGIN RSA " + "PRIVATE KEY",
        "AK" + "IA",
    )
    dashes = (b"\xe2\x80\x94", b"\xe2\x80\x93")
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in path.parts for part in (".git", "__pycache__", ".pytest_cache", ".venv")):
            continue
        data = path.read_bytes()
        text = data.decode("utf-8", errors="replace")
        for needle in needles:
            assert needle not in text, f"{needle} in {path}"
        for dash in dashes:
            assert dash not in data, f"dash in {path}"
