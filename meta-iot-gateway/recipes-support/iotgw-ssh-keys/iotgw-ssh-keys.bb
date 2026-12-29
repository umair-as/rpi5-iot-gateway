SUMMARY = "SSH public keys accepted for the devel account"
DESCRIPTION = "Installs the key file sshd reads on every image. It sits on the \
verified root, so an update replaces or revokes a key; ~/.ssh on /data is ignored."
HOMEPAGE = "https://github.com/umair-as/rpi5-iot-gateway"
LICENSE = "MIT"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/MIT;md5=0835ade698e0bcf8506ecda2f7b4f302"

# Set in kas/local.yml: a file with one public key per line.
IOTGW_DEVEL_AUTH_KEYS_FILE ?= ""

S = "${UNPACKDIR}"

# The key file lives outside the layer: without this a changed key would not
# rebuild the package.
do_install[file-checksums] += "${@' '.join('%s:%s' % (f, os.path.exists(f)) for f in (d.getVar('IOTGW_DEVEL_AUTH_KEYS_FILE') or '').split())}"

# SSH is key-only: without a usable key the image has no way in over the network.
# Accepts only the types sshd accepts (PubkeyAcceptedAlgorithms, 99-iotgw.conf).
do_install() {
    keys="${IOTGW_DEVEL_AUTH_KEYS_FILE}"
    [ -n "$keys" ] || bbfatal "IOTGW_DEVEL_AUTH_KEYS_FILE is not set in kas/local.yml (scripts/ssh-key-init.sh creates the key)"
    [ -f "$keys" ] || bbfatal "IOTGW_DEVEL_AUTH_KEYS_FILE names a file that does not exist: $keys"
    grep -qE '^(ssh-mldsa44-ed25519|ssh-ed25519|ssh-rsa) AAAA' "$keys" || \
        bbfatal "IOTGW_DEVEL_AUTH_KEYS_FILE holds no public key that sshd accepts: $keys"
    if grep -vE '^(ssh-mldsa44-ed25519|ssh-ed25519|ssh-rsa) AAAA|^#|^[[:space:]]*$' "$keys" | grep -q .; then
        bbfatal "IOTGW_DEVEL_AUTH_KEYS_FILE has a line that is not a public key sshd accepts: $keys"
    fi
    # Root-owned and world-readable: sshd reads it as the account.
    install -d -m 0755 ${D}${sysconfdir}/ssh/authorized_keys.d
    install -m 0644 "$keys" ${D}${sysconfdir}/ssh/authorized_keys.d/devel
}

FILES:${PN} = "${sysconfdir}/ssh/authorized_keys.d/devel"

RDEPENDS:${PN} = "openssh-sshd"
