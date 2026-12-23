"""ota-smoke-target.sh: a log it could not read never counts as a clean log.

The two checks are cut out of the shipped script by their section markers and
run with stubbed ausearch and journalctl.
"""

import os
import pathlib
import re
import subprocess

import pytest

SCRIPTS = pathlib.Path(__file__).resolve().parents[2]
SMOKE = pathlib.Path(
    os.environ.get("SMOKE_SCRIPT", SCRIPTS / "ota" / "ota-smoke-target.sh")
)
HELPERS = SCRIPTS / "lib" / "target-check.sh"

RECORD = "type=SYSCALL msg=audit(1.0:1): arch=c00000b7 success=yes"
AVC = "type=AVC msg=audit(1.0:2): avc:  denied  { write } for pid=1"
USER_AVC = "type=USER_AVC msg=audit(1.0:3): pid=1 msg='avc:  denied  { status }'"
# A record that only mentions a denial is not one.
MENTION = "type=USER_CMD msg=audit(1.0:4): cmd=grep avc: denied"

WIFI = (
    "ieee80211 phy0: brcmf_p2p_send_action_frame: "
    "Unknown Frame: category 0x5, action 0x1"
)
DX = [
    "dx_dma_pcie 0001:01:00.0: dw->dx_ver: 3",
    "debugfs: '0001:01:00.0' already exists in 'dmaengine'",
    "dx_dma_pcie 0001:01:00.0: [dx_dma_pcie_probe] Probe Done!!",
]


def block(start: str) -> str:
    """The script from the line starting with `start` to the next separator."""
    m = re.search(
        rf"^{re.escape(start)}.*?(?=^# -{{20,}}$)",
        SMOKE.read_text(),
        re.DOTALL | re.MULTILINE,
    )
    assert m, f"{start!r} not found in {SMOKE}"
    return m.group(0)


def run(tmp_path: pathlib.Path, stubs: str, body: str) -> str:
    script = f'. "{HELPERS}"\n{stubs}\n{body}\ntc_result\n'
    r = subprocess.run(
        ["bash", "-u", "-c", script],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert "RESULT" in r.stdout, r.stderr
    return re.sub(r"\x1b\[\d+m", "", r.stdout)


def avc_check(tmp_path, lines, rc=0, filtered_rc=None):
    """filtered_rc: exit status, without output, of a read limited by -m."""
    log = tmp_path / "audit.log"
    log.write_text("".join(f"{line}\n" for line in lines))
    limited = (
        ""
        if filtered_rc is None
        else f'case " $* " in *" -m "*) return {filtered_rc} ;; esac\n'
    )
    stubs = f'ausearch() {{\n{limited}cat "{log}"; return {rc}; }}'
    body = block("# AVC denials this boot.").replace(
        "/var/log/audit/audit.log", str(log)
    )
    return run(tmp_path, stubs, body)


def test_avc_clean_records_pass_with_the_record_count(tmp_path):
    out = avc_check(tmp_path, [RECORD, RECORD, MENTION])
    assert "PASS no AVC denials logged this boot (3 audit records read)" in out


def test_avc_denials_are_left_for_triage(tmp_path):
    out = avc_check(tmp_path, [RECORD, AVC, USER_AVC, MENTION])
    assert "SKIP AVC denials — 2 this boot in 4 audit records" in out
    assert "fail=0" in out


def test_avc_failed_filtered_read_does_not_hide_a_denial(tmp_path):
    out = avc_check(tmp_path, [RECORD, AVC], filtered_rc=2)
    assert "PASS" not in out


@pytest.mark.parametrize(
    ("lines", "rc"),
    [([], 0), ([], 1), ([RECORD, RECORD], 1), ([RECORD, AVC], 2)],
    ids=["empty", "failed", "partial-clean-then-failed", "partial-denied-then-failed"],
)
def test_avc_unusable_read_is_skipped(tmp_path, lines, rc):
    out = avc_check(tmp_path, lines, rc=rc)
    assert "PASS" not in out
    assert "not evidence of zero" in out


def test_avc_parser_failure_is_skipped(tmp_path):
    log = 'awk() { command awk "$@"; return 2; }\n'
    (tmp_path / "audit.log").write_text(f"{RECORD}\n")
    stubs = log + f'ausearch() {{ cat "{tmp_path}/audit.log"; }}'
    body = block("# AVC denials this boot.").replace(
        "/var/log/audit/audit.log", f"{tmp_path}/audit.log"
    )
    out = run(tmp_path, stubs, body)
    assert "PASS" not in out


def kernel_check(tmp_path, errors, rc=0, any_message="Booting Linux", any_rc=0):
    log = tmp_path / "errors"
    log.write_text("".join(f"{line}\n" for line in errors))
    stubs = f"""journalctl() {{
    case " $* " in
        *" -p err "*) cat "{log}"; return {rc} ;;
        *) printf '%s' "{any_message}"; return {any_rc} ;;
    esac
}}"""
    return run(tmp_path, stubs, block('section "Quick dmesg sanity"'))


def test_kernel_known_lines_pass_and_wifi_is_counted(tmp_path):
    out = kernel_check(tmp_path, [*DX, WIFI, WIFI, WIFI])
    assert "PASS no kernel errors" in out
    assert "3 known Wi-Fi message(s) ignored" in out


def test_kernel_no_errors_at_all_pass(tmp_path):
    assert "PASS no kernel errors" in kernel_check(tmp_path, [])


@pytest.mark.parametrize(
    "line",
    [
        WIFI.replace("action 0x1", "action 0x2"),
        WIFI + " (retry)",
        "prefix " + WIFI,
        WIFI.replace("phy0", "phy1"),
        DX[2] + " again",
        "EXT4-fs error (device mmcblk0p5): bad block",
    ],
)
def test_kernel_unexpected_line_fails_beside_known_ones(tmp_path, line):
    out = kernel_check(tmp_path, [*DX, WIFI, line, WIFI])
    assert "FAIL 1 kernel error lines" in out
    assert "2 known Wi-Fi message(s) ignored" in out
    assert line in out


@pytest.mark.parametrize("errors", [[], [WIFI]], ids=["no-output", "partial"])
def test_kernel_journalctl_failure_is_not_a_pass(tmp_path, errors):
    out = kernel_check(tmp_path, errors, rc=1)
    assert "PASS" not in out and "fail=1" in out


def test_kernel_failed_control_read_is_not_a_pass(tmp_path):
    out = kernel_check(tmp_path, [], any_message="", any_rc=1)
    assert "PASS" not in out and "fail=1" in out


def test_kernel_unreadable_journal_is_skipped(tmp_path):
    out = kernel_check(tmp_path, [], any_message="")
    assert "PASS" not in out and "SKIP kernel errors" in out


def test_kernel_filter_failure_is_not_a_pass(tmp_path):
    body = block('section "Quick dmesg sanity"').replace("benign='", "benign='(", 1)
    stubs = "journalctl() { echo 'EXT4-fs error'; }"
    out = run(tmp_path, stubs, body)
    assert "PASS" not in out and "fail=1" in out
