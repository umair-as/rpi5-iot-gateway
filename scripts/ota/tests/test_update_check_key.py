"""How ota-update-check.sh hands the device key to curl."""

import json
import pathlib
import subprocess

import pytest

SCRIPT = (
    pathlib.Path(__file__).resolve().parents[3]
    / "meta-iot-gateway/recipes-ota/ota-updater/files/ota-update-check.sh"
)


def curl_args(tmp_path, **conf):
    for name in ("dev.crt", "dev.key", "ca.crt", "ssl.cnf"):
        (tmp_path / name).write_text("x")
    cfg = tmp_path / "updater.conf"
    base = {
        "server_url": "https://ota.example.invalid",
        "device_cert": str(tmp_path / "dev.crt"),
        "device_key": str(tmp_path / "dev.key"),
        "ca_cert": str(tmp_path / "ca.crt"),
    }
    cfg.write_text(json.dumps({**base, **conf}, indent=1))
    body = SCRIPT.read_text()
    assert body.rstrip().endswith('main "$@"')
    lib = tmp_path / "lib.sh"
    lib.write_text(body.rstrip().removesuffix('main "$@"'))
    fake = tmp_path / "curl"
    fake.write_text('#!/bin/sh\nprintf "%s\\n" "conf=$OPENSSL_CONF" "$@"\n')
    fake.chmod(0o755)
    run = f"""
        . {lib}
        PATH={tmp_path}:$PATH
        validate_engine_key_matches_cert() {{ echo "checked $2" >&2; }}
        load_config; fetch_manifest_once
    """
    r = subprocess.run(
        ["bash", "-c", run],
        env={"PATH": "/usr/bin:/bin", "OTA_CONFIG": str(cfg)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode == 0, r.stderr
    return " ".join(r.stdout.splitlines()), r.stderr


@pytest.mark.parametrize("uri", ["handle:0x81000010", "0x81000010"])
def test_tpm_key_uses_the_provider(tmp_path, uri):
    cnf = str(tmp_path / "ssl.cnf")
    out, err = curl_args(tmp_path, device_key_uri=uri, openssl_conf=cnf)
    assert "--engine tpm2 --key-type PROV --key handle:0x81000010" in out
    assert f"conf={cnf}" in out
    assert "checked 0x81000010" in err
    assert "dev.key" not in out


def test_named_engine_is_still_possible(tmp_path):
    out, _ = curl_args(
        tmp_path, device_key_uri="handle:0x81000001", device_key_engine="tpm2tss"
    )
    assert "--engine tpm2tss --key-type ENG --key 0x81000001" in out


def test_default_is_the_key_file(tmp_path):
    out, _ = curl_args(tmp_path, device_key_uri="")
    assert f"--key {tmp_path}/dev.key --cert {tmp_path}/dev.crt" in out
    assert "--engine" not in out
