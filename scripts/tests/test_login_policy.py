"""Login policy of every image: SSH takes only devel's key, the console a password."""
import os
import pty
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
LAYER = REPO / "meta-iot-gateway"
SSHD_CONF = LAYER / "recipes-security/iotgw-sshd-hardening/files"
SHA512 = "$6$salt$" + "a" * 86


def first_values(*names):
    """sshd keeps the first value of a keyword, reading drop-ins in lexical order."""
    out = {}
    for name in sorted(names):
        for line in (SSHD_CONF / name).read_text().splitlines():
            if line and not line.startswith("#"):
                key, value = line.split(None, 1)
                out.setdefault(key.lower(), value)
    return out


@pytest.mark.parametrize("files", [["99-iotgw.conf"], ["99-iotgw.conf", "10-iotgw-prod-auth.conf"]],
                         ids=["dev", "prod"])
def test_ssh_is_devel_with_a_key_only(files):
    conf = first_values(*files)
    assert conf["allowusers"] == "devel"
    assert conf["permitrootlogin"] == "no"
    assert conf["passwordauthentication"] == "no"
    assert conf["kbdinteractiveauthentication"] == "no"
    assert conf["authorizedkeysfile"] == "/etc/ssh/authorized_keys.d/%u"


@pytest.mark.parametrize("root,devel,ok", [
    (SHA512, SHA512, True),
    ("$y$j9T$salt$hash", SHA512, True),
    ("*", SHA512, False),
    (SHA512, "*", False),
    ("", SHA512, False),
    (SHA512, "$1$salt$hash", False),
    (SHA512, "$5$salt$hash", False),
    (SHA512, None, False),
])
def test_prod_gate_needs_strong_passwords(tmp_path, root, devel, ok):
    text = (LAYER / "classes/iotgw-rootfs.bbclass").read_text()
    body = re.search(r"^iotgw_rootfs_prod_passwords\(\) \{\n.*?^\}\n", text, re.M | re.S).group(0)
    body = (body.replace("${IOTGW_PROD_HYGIENE_GATE}", "1")
            .replace("${IMAGE_ROOTFS}${sysconfdir}", str(tmp_path)))
    users = {"root": root, "devel": devel}
    (tmp_path / "shadow").write_text("".join(
        f"{u}:{p}:1::::::\n" for u, p in users.items() if p is not None))
    script = 'bbfatal() { echo "$*" >&2; exit 1; }\n' + body + "iotgw_rootfs_prod_passwords\n"
    r = subprocess.run(["sh", "-c", script], capture_output=True, text=True)
    assert (r.returncode == 0) is ok, r.stderr


def set_passwords(conf, answers):
    pid, fd = pty.fork()
    if pid == 0:
        os.execv(REPO / "scripts/set-image-password.sh", ["set-image-password.sh", str(conf)])
    out = b""
    pending = list(answers)
    seen = 0
    while True:
        try:
            chunk = os.read(fd, 1024)
        except OSError:
            break
        if not chunk:
            break
        out += chunk
        if out.count(b": ") > seen and out.endswith(b": ") and pending:
            seen = out.count(b": ")
            os.write(fd, pending.pop(0).encode() + b"\n")
    return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), out.decode()


ROOT_PW, DEVEL_PW = "correct-horse-1$x", "battery-staple-2"


@pytest.fixture
def conf(tmp_path):
    f = tmp_path / "local.yml"
    f.write_text('    IOTGW_ROOT_PASSWORD_HASH = "old"\n    # IOTGW_DEVEL_PASSWORD_HASH = "$6$...."\n    KEEP = "1"\n')
    return f


@pytest.mark.skipif(not shutil.which("openssl"), reason="needs openssl")
def test_set_image_password_stores_only_hashes(conf):
    rc, out = set_passwords(conf, [ROOT_PW, ROOT_PW, DEVEL_PW, DEVEL_PW])
    text = conf.read_text()
    assert rc == 0, out
    assert ROOT_PW not in out + text and DEVEL_PW not in out + text
    assert conf.stat().st_mode & 0o077 == 0
    assert 'KEEP = "1"' in text
    for name, pw in (("ROOT", ROOT_PW), ("DEVEL", DEVEL_PW)):
        digest = re.search(rf'^    IOTGW_{name}_PASSWORD_HASH = "(.+)"$', text, re.M).group(1)
        again = subprocess.run(["openssl", "passwd", "-6", "-salt", digest.split("$")[2], "-stdin"],
                               input=pw + "\n", capture_output=True, text=True).stdout.strip()
        assert again == digest


@pytest.mark.parametrize("answers", [["short"], [ROOT_PW, "something-else-1"], [ROOT_PW] * 3],
                         ids=["short", "mismatch", "reused"])
def test_set_image_password_refuses(conf, answers):
    before = conf.read_text()
    rc, _ = set_passwords(conf, answers)
    assert rc != 0 and conf.read_text() == before
