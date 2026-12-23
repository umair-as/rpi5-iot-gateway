"""run-target-checks.sh allows one run per device at a time.

The checks count SELinux denials on the device, so parallel runs count each
other's. ssh is a shell-function stub; no connection is made.
"""

from __future__ import annotations

import os
import pathlib
import subprocess

import pytest

RUNNER = pathlib.Path(__file__).resolve().parents[2] / "run-target-checks.sh"

# "ssh -G" resolves board-alias to the address; a check blocks while $HOLD exists.
STUBS = r"""
ssh() {
    if [ "$1" = -G ]; then
        case "${!#}" in board-alias) echo "hostname 192.0.2.1" ;; *) echo "hostname ${!#}" ;; esac
        return 0
    fi
    cat >/dev/null
    echo STUB_CHECK_RAN
    while [ -e "$HOLD" ]; do sleep 0.05; done
}
"""


@pytest.fixture
def start(tmp_path):
    stubs = tmp_path / "stubs.sh"
    stubs.write_text(STUBS)
    procs = []

    def _start(target: str, hold: pathlib.Path) -> subprocess.Popen:
        env = {
            **os.environ,
            "BASH_ENV": str(stubs),
            "XDG_RUNTIME_DIR": str(tmp_path),
            "HOLD": str(hold),
        }
        p = subprocess.Popen(
            ["bash", str(RUNNER), target, "ota-fit-slot"],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        procs.append(p)
        return p

    yield _start
    for p in procs:
        p.kill()
        p.wait()


def wait_until_checking(p: subprocess.Popen) -> None:
    assert p.stdout
    assert any("STUB_CHECK_RAN" in line for line in p.stdout)


@pytest.mark.parametrize("second", ["192.0.2.1", "board-alias"])
def test_second_run_on_the_same_device_is_refused(start, tmp_path, second):
    hold = tmp_path / "hold"
    hold.touch()
    first = start("192.0.2.1", hold)
    wait_until_checking(first)

    out, err = start(second, tmp_path / "none").communicate(timeout=20)
    assert "STUB_CHECK_RAN" not in out
    assert "another target-checks run is using 192.0.2.1" in err

    hold.unlink()
    first.communicate(timeout=20)
    assert first.returncode == 0
    after = start(second, tmp_path / "none")
    after.communicate(timeout=20)
    assert after.returncode == 0


def test_refusal_exits_2(start, tmp_path):
    hold = tmp_path / "hold"
    hold.touch()
    wait_until_checking(start("192.0.2.1", hold))
    p = start("192.0.2.1", tmp_path / "none")
    p.communicate(timeout=20)
    assert p.returncode == 2


def test_another_device_is_not_blocked(start, tmp_path):
    hold = tmp_path / "hold"
    hold.touch()
    wait_until_checking(start("192.0.2.1", hold))
    p = start("192.0.2.2", tmp_path / "none")
    p.communicate(timeout=20)
    assert p.returncode == 0
