# ── FIT signing guard (signed-or-fail policy) ────────────────────────────────
# Hard-fails the build when the build-time FIT signing key is not usable
# (which would otherwise yield an unsigned FIT that the hardened U-Boot, CONFIG_FIT_SIGNATURE=y, cannot boot anyway).
#
# The in-band FIT signer is ALWAYS the file key: iotgw-fit-image feeds the
# upstream kernel-fit-image class from UBOOT_SIGN_KEYDIR / UBOOT_SIGN_KEYNAME, so
# this guard requires that file key (.crt + .key). YubiKey / SoftHSM are trust
# roots (DTB pubkeys) + the out-of-band resigner (scripts/fit-signing/sign_fit.py) — a YK
# public cert cannot sign the build-time FIT — and are validated elsewhere
# (kernel recipe do_deploy + iotgw-uboot-prod-key-guard). There is NO unsigned
# escape hatch.
#
# Modeled on iotgw-uboot-prod-key-guard: a task on the u-boot recipe, before
# do_configure, so it fails the BUILD early (before the kernel/rootfs compile)
# WITHOUT blocking `bitbake -e` / `make parse` / `make layers` for keyless
# metadata inspection. Inherited via u-boot_%.bbappend.
#
# The key size is checked too, for the file key and for each DTB trust root that
# is switched on: mkimage and fdt_add_pubkey accept an RSA-2048 key under an
# "rsa4096" algorithm name, and the mismatch only shows when a signature is
# verified, late in the build or at boot.

# Certificates whose key size must match FIT_SIGN_ALG. A PKCS#11 keydir has no
# file to read.
def iotgw_fit_signing_certs(d):
    pairs = [('UBOOT_SIGN_KEYDIR', 'UBOOT_SIGN_KEYNAME')]
    for root in ('YK', 'SOFTHSM'):
        if d.getVar('IOTGW_FIT_TRUST_%s_KEY' % root) == '1':
            pairs.append(('IOTGW_FIT_%s_KEYDIR' % root, 'IOTGW_FIT_%s_KEYNAME' % root))
    certs = []
    for keydir, keyname in pairs:
        keydir = (d.getVar(keydir) or '').strip()
        if keydir and not keydir.startswith('pkcs11:'):
            certs.append(os.path.join(keydir, '%s.crt' % (d.getVar(keyname) or '').strip()))
    return certs

python do_iotgw_fit_signing_guard() {
    import os
    import re
    import subprocess

    keydir = (d.getVar('UBOOT_SIGN_KEYDIR') or '').strip()
    keyname = (d.getVar('UBOOT_SIGN_KEYNAME') or '').strip()

    # An operator may point UBOOT_SIGN_KEYDIR at a PKCS#11 URI for in-band HSM
    # signing (e.g. SoftHSM); then there is no key *file* to stat and the engine
    # validates at sign time. Only file-based keydirs are checked here.
    missing = []
    if keydir.startswith('pkcs11:'):
        bb.debug(1, 'iotgw-fit-signing-guard: PKCS#11 in-band signer configured.')
    elif not keydir or not keyname:
        missing.append('UBOOT_SIGN_KEYDIR / UBOOT_SIGN_KEYNAME are unset')
    else:
        crt = os.path.join(keydir, keyname + '.crt')
        key = os.path.join(keydir, keyname + '.key')
        if not os.path.isfile(crt):
            missing.append('missing cert: ' + crt)
        if not os.path.isfile(key):
            missing.append('missing private key: ' + key)

    if missing:
        bb.fatal(
            '\n'
            'FIT signing is required but the build-time signing key is not usable.\n'
            'The in-band FIT signer is the file key '
            '(UBOOT_SIGN_KEYDIR/UBOOT_SIGN_KEYNAME.{crt,key}):\n'
            '  - ' + '\n  - '.join(missing) + '\n\n'
            'This is operator-generated key material (gitignored, never shipped).\n'
            'Create kas/local.yml from kas/local.yml.example, set the fit_signing\n'
            'block (UBOOT_SIGN_KEYDIR / UBOOT_SIGN_KEYNAME) to point at your key,\n'
            'or generate one per docs/FIT_BOOT_SIGNING.md ("Generate FIT Signing\n'
            'Keys"). YubiKey / SoftHSM are trust roots + the out-of-band resigner;\n'
            'they do NOT replace the build-time file key.'
        )

    alg = d.getVar('FIT_SIGN_ALG') or ''
    want = re.match(r'rsa(\d+)$', alg)
    if not want:
        bb.fatal('FIT_SIGN_ALG is "%s"; this distro signs FITs with rsa<bits>.' % alg)

    wrong = []
    for crt in iotgw_fit_signing_certs(d):
        r = subprocess.run([d.expand('${STAGING_BINDIR_NATIVE}/openssl'),
                            'x509', '-in', crt, '-noout', '-text'],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        size = re.search(r'Public-Key: \((\d+) bit', r.stdout)
        if r.returncode or not size:
            wrong.append('%s: cannot read the certificate' % crt)
        elif 'Public Key Algorithm: rsaEncryption' not in r.stdout:
            wrong.append('%s: not an RSA key' % crt)
        elif size.group(1) != want.group(1):
            wrong.append('%s: %s-bit key' % (crt, size.group(1)))

    if wrong:
        bb.fatal(
            '\n'
            'FIT_SIGN_ALG is "%s", but these FIT certificates do not match it:\n'
            '  - %s\n\n'
            'Replace the key and its certificate (docs/FIT_BOOT_SIGNING.md, '
            '"Generate FIT Signing Keys").' % (alg, '\n  - '.join(wrong))
        )

    bb.debug(1, 'iotgw-fit-signing-guard: FIT signing keys present and %s, passes.' % alg)
}

do_iotgw_fit_signing_guard[depends] += "openssl-native:do_populate_sysroot"
# Track the certificates by content: a replaced key must be checked again.
do_iotgw_fit_signing_guard[file-checksums] += "${@' '.join('%s:%s' % (c, os.path.exists(c)) for c in iotgw_fit_signing_certs(d))}"

addtask iotgw_fit_signing_guard before do_configure after do_patch
