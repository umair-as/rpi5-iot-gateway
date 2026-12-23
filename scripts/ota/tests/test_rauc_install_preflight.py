"""How iotgw-rauc-install hands the streaming key to its preflight curl."""

import pathlib
import subprocess

import pytest

SCRIPT = (
    pathlib.Path(__file__).resolve().parents[3]
    / "meta-iot-gateway/recipes-ota/rauc/files/iotgw-rauc-install.sh"
)
START = "_read_streaming_tls() {"
END = "# ── ota-certs-provision"
PREFLIGHT = "_preflight_url() {"
PREFLIGHT_END = "# ── mount state restore"


def preflight(tmp_path, key, curl_rc=0):
    body = SCRIPT.read_text()
    funcs = (
        body[body.index(START) : body.index(END)]
        + body[body.index(PREFLIGHT) : body.index(PREFLIGHT_END)]
    )
    for name in ("dev.crt", "dev.key", "ca.crt"):
        (tmp_path / name).write_text("x")
    conf = tmp_path / "system.conf"
    conf.write_text(
        "[system]\ncompatible=x\n[streaming]\n"
        f"tls-cert={tmp_path}/dev.crt\ntls-key={key}\ntls-ca={tmp_path}/ca.crt\n"
    )
    assert funcs.count('"/etc/rauc/system.conf"') == 1
    funcs = funcs.replace('"/etc/rauc/system.conf"', f'"{conf}"')
    calls = tmp_path / "calls"
    fake = tmp_path / "curl"
    fake.write_text(
        f'#!/bin/sh\necho "tcti=$TPM2OPENSSL_TCTI $*" >> {calls}\nexit {curl_rc}\n'
    )
    fake.chmod(0o755)
    run = f"""
        set -euo pipefail
        PATH={tmp_path}:$PATH
        URL_HOST=h URL_PORT=1 BUNDLE_INPUT=https://h:1/b.raucb
        _log() {{ :; }}; _spin_start() {{ :; }}; _check_ok() {{ echo ok; }}
        _check_fail() {{ echo "fail $2"; }}; die() {{ echo "die $*"; exit 9; }}
        {funcs}
        _preflight_url
    """
    r = subprocess.run(
        ["bash", "-c", run],
        env={"PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    return r, calls.read_text() if calls.exists() else ""


def test_tpm_handle_uses_the_provider(tmp_path):
    r, call = preflight(tmp_path, "handle:0x81000010")
    assert r.returncode == 0, r.stderr
    assert "--engine tpm2 --key-type PROV --key handle:0x81000010" in call
    assert "tcti=device:/dev/tpmrm0" in call


def test_file_key_is_passed_as_is(tmp_path):
    r, call = preflight(tmp_path, tmp_path / "dev.key")
    assert r.returncode == 0, r.stderr
    assert f"--key {tmp_path}/dev.key" in call
    assert "--engine" not in call


def test_pkcs11_is_left_to_rauc(tmp_path):
    r, call = preflight(tmp_path, "pkcs11:token=t")
    assert r.returncode == 0, r.stderr
    assert call == ""


@pytest.mark.parametrize("key", ["handle:0x81000010", "/nonexistent/device.key"])
def test_failure_is_reported(tmp_path, key):
    r, _ = preflight(tmp_path, key, curl_rc=58)
    assert r.returncode == 1
    assert "fail" in r.stdout
