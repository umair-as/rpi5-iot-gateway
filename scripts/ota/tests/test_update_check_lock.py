"""ota-update-check.sh keeps its lock without handing the descriptor to rauc."""

import pathlib
import subprocess

SCRIPT = (
    pathlib.Path(__file__).resolve().parents[3]
    / "meta-iot-gateway/recipes-ota/ota-updater/files/ota-update-check.sh"
)


def test_rauc_does_not_inherit_the_lock(tmp_path):
    body = SCRIPT.read_text().rstrip()
    lib = tmp_path / "lib.sh"
    lib.write_text(
        body.removesuffix('main "$@"').replace(
            'readonly LOCK_FILE="${STATE_DIR}/updater.lock"',
            f'readonly LOCK_FILE="{tmp_path}/updater.lock"',
        )
    )
    fake = tmp_path / "rauc"
    fake.write_text(
        f"#!/bin/sh\nls -l /proc/self/fd > {tmp_path}/fds\nprintf '%s ' \"$@\" >> {tmp_path}/calls\necho '{{}}'\n"
    )
    fake.chmod(0o755)
    r = subprocess.run(
        [
            "bash",
            "-c",
            f"""
                . {lib}
                acquire_lock
                get_installed_version
                flock -n {tmp_path}/updater.lock true && echo LOCK-LOST
                true
            """,
        ],
        env={"PATH": f"{tmp_path}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert "status --detailed" in (tmp_path / "calls").read_text(), r.stderr
    assert "updater.lock" not in (tmp_path / "fds").read_text()
    assert "LOCK-LOST" not in r.stdout


def test_every_rauc_call_goes_through_the_wrapper():
    code = [
        line.strip()
        for line in SCRIPT.read_text().splitlines()
        if not line.lstrip().startswith(("#", "log_"))
    ]
    direct = [
        line
        for line in code
        if any(
            f"{p}rauc {v}" in line
            for p in ("(", "if ", " ")
            for v in ("status", "install")
        )
        and "run_rauc" not in line
    ]
    assert direct == []
