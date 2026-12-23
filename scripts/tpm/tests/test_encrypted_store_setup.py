"""iotgw-encrypted-store-setup.sh must only format a store it has just created.

Privileged commands are shell-function stubs loaded through BASH_ENV. The
LUKS label is kept in a file, so a run sees what an earlier one left behind.
"""

from __future__ import annotations

import os
import pathlib
import subprocess

import pytest

SCRIPT = (
    pathlib.Path(__file__).resolve().parents[3]
    / "meta-iot-gateway/recipes-security/iotgw-encrypted-store/files"
    / "iotgw-encrypted-store-setup.sh"
)

STUBS = r"""
id() { printf '0\n'; }
log_call() { printf '%s\n' "$*" >> "$W/calls"; }
[() {
    case "$1 $2" in
        "-d /data"|"-c /dev/tpmrm0") return 0 ;;
        "-f /etc/default/iotgw-encrypted-store") return 1 ;;
        "-e /dev/mapper/"*) builtin [ -e "$W/mapped" ]; return ;;
    esac
    builtin [ "$@"
}
cryptsetup() {
    case "$1" in
        isLuks) builtin [ "$(head -c 4 "$2")" = LUKS ] ;;
        luksDump) printf 'Label:         \t%s\n  0: systemd-tpm2\n' "$(cat "$W/label")" ;;
        luksFormat)
            log_call "$*"
            while builtin [ $# -gt 1 ]; do
                if builtin [ "$1" = --label ]; then printf '%s' "$2" > "$W/label"; fi
                shift
            done
            builtin [ "${FORMAT_RC:-0}" = 0 ] || return "$FORMAT_RC"
            printf LUKS > "$1" ;;
        config) printf '%s' "$3" > "$W/label" ;;
        open) log_call "$*"; : > "$W/mapped" ;;
        status) printf '  device:  /dev/loop7\n' ;;
        *) log_call "UNEXPECTED cryptsetup $*"; return 98 ;;
    esac
}
losetup() { printf '%s\n' "$BACKFILE"; }
sync() { :; }
blkid() {
    builtin [ -z "${BLKID_RC:-}" ] || return "$BLKID_RC"
    builtin [ -s "$W/fs" ] || return 2
    cat "$W/fs"
}
mkfs.ext4() { log_call "mkfs.ext4 $*"; printf 'ext4\n' > "$W/fs"; }
systemd-cryptenroll() { log_call "UNEXPECTED systemd-cryptenroll"; return 98; }
"""


class Store:
    def __init__(self, tmp: pathlib.Path) -> None:
        self.w = tmp
        (tmp / "stubs").write_text(STUBS)
        self.image = tmp / "store" / "store.luks2.img"

    def existing(self, *, label: str = "(no label)", fs: str = "ext4\n") -> None:
        self.image.parent.mkdir()
        self.image.write_text("LUKS")
        (self.w / "label").write_text(label)
        (self.w / "fs").write_text(fs)

    def run(self, **env: str) -> subprocess.CompletedProcess[str]:
        base = {
            "BASH_ENV": str(self.w / "stubs"),
            "W": str(self.w),
            "STORE_DIR": str(self.image.parent),
            "BACKFILE": str(self.image),
            "SIZE_MIB": "1",
        }
        return subprocess.run(
            ["bash", str(SCRIPT)],
            env={**os.environ, **base, **env},
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    def called(self, prefix: str) -> int:
        calls = self.w / "calls"
        lines = calls.read_text().splitlines() if calls.exists() else []
        assert not any(c.startswith("UNEXPECTED") for c in lines), lines
        return sum(c.startswith(prefix) for c in lines)

    def label(self) -> str:
        return (self.w / "label").read_text()


@pytest.fixture
def store(tmp_path: pathlib.Path) -> Store:
    return Store(tmp_path)


def test_first_run_formats_once_and_a_second_run_changes_nothing(store):
    for _ in range(2):
        r = store.run()
        assert r.returncode == 0, r.stderr
    assert store.called("luksFormat") == 1
    assert store.called("mkfs.ext4") == 1
    assert store.label() == "encstore"


def test_store_from_an_older_image_is_kept(store):
    store.existing()
    r = store.run()
    assert r.returncode == 0, r.stderr
    assert store.called("luksFormat") == store.called("mkfs.ext4") == 0


@pytest.mark.parametrize(
    "fs,blkid_rc", [("", ""), ("ext4\n", "4"), ("ext4\n", "8"), ("xfs\n", "")]
)
def test_failed_or_foreign_probe_never_formats(store, fs, blkid_rc):
    store.existing(fs=fs)
    r = store.run(BLKID_RC=blkid_rc)
    assert r.returncode != 0
    assert store.called("mkfs.ext4") == 0


def test_probe_error_on_a_new_store_never_formats(store):
    store.existing(label="encstore-new", fs="")
    assert store.run(BLKID_RC="8").returncode != 0
    assert store.called("mkfs.ext4") == 0


def test_interrupted_mkfs_is_finished_on_the_next_run(store):
    store.existing(label="encstore-new", fs="")
    r = store.run()
    assert r.returncode == 0, r.stderr
    assert store.called("mkfs.ext4") == 1
    assert store.label() == "encstore"


def test_interrupted_luks_format_leaves_no_image(store):
    assert store.run(FORMAT_RC="1").returncode != 0
    assert not store.image.exists()
    r = store.run()
    assert r.returncode == 0, r.stderr


def test_image_without_luks_header_is_not_formatted(store):
    store.existing()
    store.image.write_text("damaged")
    assert store.run().returncode != 0
    assert store.called("luksFormat") == 0
    assert store.image.read_text() == "damaged"


def test_mapping_backed_by_another_file_is_refused(store):
    store.existing()
    (store.w / "mapped").touch()
    other = store.w / "other"
    other.touch()
    assert store.run(BACKFILE=str(other)).returncode != 0
    assert store.run().returncode == 0
