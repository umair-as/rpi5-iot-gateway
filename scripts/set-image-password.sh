#!/usr/bin/env bash
# Prompt for the root and devel passwords and store their sha512crypt hashes in
# kas/local.yml. They serve the serial console, sudo and newrole on every image;
# SSH does not accept them. The passwords are never written or printed.
#
# Usage: scripts/set-image-password.sh [FILE]     (default kas/local.yml)

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONF="${1:-${REPO_ROOT}/kas/local.yml}"

command -v openssl >/dev/null || { echo "openssl not found" >&2; exit 1; }
[ -f "$CONF" ] || { echo "$CONF not found; copy kas/local.yml.example first" >&2; exit 1; }

exec python3 - "$CONF" 3<&0 <<'PY'
import getpass
import os
import re
import subprocess
import sys
import tempfile

MIN = 10
path = os.path.realpath(sys.argv[1])
sys.stdin = os.fdopen(3)
with open(path) as f:
    text = f.read()


def line_re(name):
    return re.compile(r'^([ \t]+)(?:#[ \t]*)?%s[ \t]*\??=.*$' % name, re.M)


names = {"root": "IOTGW_ROOT_PASSWORD_HASH", "devel": "IOTGW_DEVEL_PASSWORD_HASH"}
for name in names.values():
    n = len(line_re(name).findall(text))
    if n != 1:
        sys.exit("expected one %s line in %s, found %d" % (name, path, n))

seen = set()
for user, name in names.items():
    pw = getpass.getpass("New password for %s: " % user)
    if len(pw) < MIN:
        sys.exit("too short: use at least %d characters. Nothing was changed." % MIN)
    if pw in seen:
        sys.exit("root and devel need different passwords. Nothing was changed.")
    if getpass.getpass("Repeat: ") != pw:
        sys.exit("the passwords differ. Nothing was changed.")
    seen.add(pw)
    digest = subprocess.run(["openssl", "passwd", "-6", "-stdin"], input=pw + "\n",
                            capture_output=True, text=True, check=True).stdout.strip()
    if not re.fullmatch(r"\$6\$[./0-9A-Za-z]+\$[./0-9A-Za-z]{86}", digest):
        sys.exit("openssl returned no valid hash. Nothing was changed.")
    text = line_re(name).sub(lambda m: '%s%s = "%s"' % (m[1], name, digest), text)

# Replace in one step; mkstemp creates the file 0600.
fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".local.yml.")
with os.fdopen(fd, "w") as f:
    f.write(text)
os.replace(tmp, path)
print("Password hashes for root and devel stored in %s" % path)
PY
