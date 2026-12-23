SUMMARY = "Install developer SSH authorized_keys for root and devel (dev builds only)"
HOMEPAGE = "https://github.com/umair-as/rpi5-iot-gateway"
LICENSE = "MIT"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/MIT;md5=0835ade698e0bcf8506ecda2f7b4f302"

# Optional: set in local.conf or KAS overlay to point to host files
# IOTGW_DEV_ROOT_AUTH_KEYS_FILE = "/path/to/root_authorized_keys"
# IOTGW_DEV_DEVEL_AUTH_KEYS_FILE = "/path/to/devel_authorized_keys"
IOTGW_DEV_ROOT_AUTH_KEYS_FILE ?= ""
IOTGW_DEV_DEVEL_AUTH_KEYS_FILE ?= ""

S = "${UNPACKDIR}"

# Produce a package even if no keys are provided, so the image build
# (DNF install) never fails on missing package.
ALLOW_EMPTY:${PN} = "1"

# The key files live outside the layer: without this a changed key would not
# rebuild the package.
do_install[file-checksums] += "${@' '.join('%s:%s' % (f, os.path.exists(f)) for f in \
    (d.getVar('IOTGW_DEV_ROOT_AUTH_KEYS_FILE'), d.getVar('IOTGW_DEV_DEVEL_AUTH_KEYS_FILE')) if f)}"

# A path that is set but unusable must stop the build: SSH is key-only, so the
# image would come up without any way in over the network.
install_auth_keys() {
    [ -f "$1" ] || bbfatal "$3 names a file that does not exist: $1"
    grep -qE '(^|[[:space:]])(ssh-|ecdsa-|sk-)[^[:space:]]+[[:space:]]+AAAA' "$1" || \
        bbfatal "$3 holds no public key: $1"
    install -d -m 0700 "$2"
    install -m 0600 "$1" "$2/authorized_keys"
}

do_install() {
    if [ -n "${IOTGW_DEV_ROOT_AUTH_KEYS_FILE}" ]; then
        install_auth_keys "${IOTGW_DEV_ROOT_AUTH_KEYS_FILE}" ${D}/root/.ssh IOTGW_DEV_ROOT_AUTH_KEYS_FILE
    else
        bbwarn "IOTGW_DEV_ROOT_AUTH_KEYS_FILE is not set: no SSH login as root on this image"
    fi

    # Ownership of /home/devel is normalized in iotgw-rauc-image.bbclass
    if [ -n "${IOTGW_DEV_DEVEL_AUTH_KEYS_FILE}" ]; then
        install_auth_keys "${IOTGW_DEV_DEVEL_AUTH_KEYS_FILE}" ${D}/home/devel/.ssh IOTGW_DEV_DEVEL_AUTH_KEYS_FILE
    else
        bbwarn "IOTGW_DEV_DEVEL_AUTH_KEYS_FILE is not set: no SSH login as devel on this image"
    fi
}

FILES:${PN} += " /root/.ssh/authorized_keys /home/devel/.ssh/authorized_keys "

RDEPENDS:${PN} = " openssh "
