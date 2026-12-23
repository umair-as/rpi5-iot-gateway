"""Which release ota-update-check.sh picks, and when it installs it."""

import json
import pathlib
import subprocess

SCRIPT = (
    pathlib.Path(__file__).resolve().parents[3]
    / "meta-iot-gateway/recipes-ota/ota-updater/files/ota-update-check.sh"
)
MINE = "iot-gateway-test"
STATUS = {
    "compatible": MINE,
    "booted": "B",
    "slots": [
        {
            "rootfs.1": {
                "bootname": "B",
                "slot_status": {"bundle": {"version": "igw.0.7.0"}},
            }
        }
    ],
}


def check(tmp_path, manifest, last_update=None):
    """Run a whole check against fake rauc and curl; return output and curl's arguments."""
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    if last_update:
        (state / "last-update").write_text(json.dumps(last_update))
    (tmp_path / "manifest").write_text(json.dumps(manifest))
    detailed = json.dumps(STATUS)
    plain = json.dumps({**STATUS, "slots": [{"rootfs.1": {"bootname": "B"}}]})
    (tmp_path / "detailed").write_text(detailed)
    (tmp_path / "plain").write_text(plain)
    fakes = {
        "rauc": f'case "$1 $2" in "install "*) echo "INSTALL $2" ;;\n'
        f'"status --detailed") cat {tmp_path}/detailed ;; *) cat {tmp_path}/plain ;; esac\n',
        "curl": f'printf "%s\\n" "$@" > {tmp_path}/curl-args; cat {tmp_path}/manifest\n',
        "busctl": "exit 1\n",
    }
    for name, body in fakes.items():
        (tmp_path / name).write_text("#!/bin/sh\n" + body)
        (tmp_path / name).chmod(0o755)
    cfg = tmp_path / "updater.conf"
    cfg.write_text(
        json.dumps(
            {
                "server_url": "https://ota.example.invalid",
                "device_cert": "",
                "ca_cert": "",
                "fetch_retries": 1,
            },
            indent=1,
        )
    )
    r = subprocess.run(
        ["bash", str(SCRIPT)],
        env={
            "PATH": f"{tmp_path}:/usr/bin:/bin",
            "OTA_CONFIG": str(cfg),
            "OTA_STATE_DIR": str(state),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    return r, (tmp_path / "curl-args").read_text()


def entry(name, **kw):
    return {"bundle_url": f"https://x/{name}", "filename": name, **kw}


def test_asks_for_its_own_compatible(tmp_path):
    _, args = check(tmp_path, entry("a", compatible=MINE))
    assert f"X-RAUC-Compatible: {MINE}" in args


def test_skips_another_products_entry(tmp_path):
    r, _ = check(
        tmp_path, [entry("other", compatible="default"), entry("a", compatible=MINE)]
    )
    assert r.returncode == 0, r.stderr
    assert "INSTALL https://x/a" in r.stdout


def test_only_other_products_is_an_error(tmp_path):
    for manifest in (
        [entry("other", compatible="default")],
        entry("other", compatible="default"),
    ):
        r, _ = check(tmp_path, manifest)
        assert r.returncode != 0
        assert "INSTALL" not in r.stdout


def test_version_is_compared_with_the_booted_slot(tmp_path):
    r, _ = check(tmp_path, entry("a", compatible=MINE, version="igw.0.7.0"))
    assert "Installed version: igw.0.7.0" in r.stderr
    assert "INSTALL" not in r.stdout
    r, _ = check(tmp_path, entry("a", compatible=MINE, version="igw.0.8.0"))
    assert "INSTALL https://x/a" in r.stdout


def test_release_without_version_is_installed_once(tmp_path):
    m = entry("a", compatible=MINE, released_at="2026-12-22T10:00:00")
    r, _ = check(tmp_path, m)
    assert "INSTALL https://x/a" in r.stdout
    r, _ = check(tmp_path, m)
    assert r.returncode == 0, r.stderr
    assert "INSTALL" not in r.stdout
    m["released_at"] = "2026-12-23T10:00:00"
    r, _ = check(tmp_path, m)
    assert "INSTALL https://x/a" in r.stdout


def test_failed_install_is_retried(tmp_path):
    m = entry("a", compatible=MINE, released_at="t1")
    r, _ = check(tmp_path, m, last_update={"version": "t1", "status": "failed"})
    assert "INSTALL https://x/a" in r.stdout
