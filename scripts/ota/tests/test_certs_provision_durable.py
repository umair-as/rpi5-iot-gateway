"""ota-certs-provision.sh must not lose the stored certificates in a crash."""

import pathlib
import subprocess

import pytest

SCRIPT = (
    pathlib.Path(__file__).resolve().parents[3]
    / "meta-iot-gateway/recipes-ota/ota-certs/files/ota-certs-provision.sh"
)


def run(tmp_path, body, path_dir=None):
    """Source the script with its fixed paths moved under tmp_path."""
    text = SCRIPT.read_text().rstrip()
    assert text.endswith('main "$@"')
    text = text.removesuffix('main "$@"')
    for old, new in (
        ('"/etc/ota"', f'"{tmp_path}/etc"'),
        ('"/data/ota/certs"', f'"{tmp_path}/data"'),
        ('"/data/ota-certs-provision.state"', f'"{tmp_path}/state"'),
    ):
        assert old in text
        text = text.replace(old, new)
    lib = tmp_path / "lib.sh"
    lib.write_text(text)
    path = f"{path_dir}:/usr/bin:/bin" if path_dir else "/usr/bin:/bin"
    return subprocess.run(
        ["bash", "-c", f". {lib}\n{body}"],
        env={"PATH": path},
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture
def certs(tmp_path):
    for d in ("etc", "data"):
        (tmp_path / d).mkdir()
    for name in ("ca.crt", "device.crt", "device.key"):
        (tmp_path / "etc" / name).write_text(f"new {name}\n")
    return tmp_path


def test_unchanged_backup_is_not_rewritten(certs):
    assert run(certs, "backup_certs_to_data").returncode == 0
    before = {p.name: p.stat().st_ino for p in (certs / "data").iterdir()}
    assert set(before) == {"ca.crt", "device.crt", "device.key"}
    assert run(certs, "backup_certs_to_data").returncode == 0
    assert {p.name: p.stat().st_ino for p in (certs / "data").iterdir()} == before


def test_empty_backup_is_repaired(certs):
    for name in ("ca.crt", "device.crt", "device.key"):
        (certs / "data" / name).write_text("")
    assert run(certs, "backup_certs_to_data").returncode == 0
    assert (certs / "data/device.key").read_text() == "new device.key\n"
    assert (certs / "data/device.key").stat().st_mode & 0o777 == 0o640


def test_content_is_flushed_before_it_replaces_the_old_file(certs):
    """A failing flush stands in for a crash: the old file must survive."""
    (certs / "data/ca.crt").write_text("old\n")
    fake = certs / "bin"
    fake.mkdir()
    (fake / "sync").write_text("#!/bin/sh\nexit 1\n")
    (fake / "sync").chmod(0o755)
    assert run(certs, "backup_certs_to_data", fake).returncode != 0
    assert (certs / "data/ca.crt").read_text() == "old\n"
    assert sorted(p.name for p in (certs / "data").iterdir()) == ["ca.crt"]


def test_pin_backup_is_stable_and_has_no_newline(certs):
    (certs / "etc/pkcs11-pin").write_text("1234\n")
    r = run(
        certs, 'normalize_pkcs11_pin_file "$PKCS11_PIN_FILE" && backup_certs_to_data'
    )
    assert r.returncode == 0, r.stderr
    pin = certs / "data/pkcs11-pin"
    assert pin.read_text() == "1234"
    inode = pin.stat().st_ino
    assert run(certs, "backup_certs_to_data").returncode == 0
    assert pin.stat().st_ino == inode


@pytest.mark.parametrize("present", [True, False])
def test_tpm_certificate_is_relabelled(certs, present):
    """RAUC may read the certificate only with its own SELinux type."""
    fake = certs / "bin"
    fake.mkdir()
    (fake / "restorecon").write_text(f'#!/bin/sh\necho "$@" >> {certs}/calls\nexit 1\n')
    (fake / "restorecon").chmod(0o755)
    cert = certs / "data/device-tpm.crt"
    if present:
        cert.write_text("cert\n")
    # A failing restorecon must not stop provisioning (the script runs with -e).
    assert run(certs, "label_tpm_cert; echo alive", fake).stdout.endswith("alive\n")
    calls = certs / "calls"
    assert (calls.read_text() if calls.exists() else "") == (
        f"{cert}\n" if present else ""
    )
