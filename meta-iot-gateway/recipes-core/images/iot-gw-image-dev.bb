SUMMARY = "IoT GW Development Image (Raspberry Pi 5)"
DESCRIPTION = "Developer-focused image with debugging tools, package management, and full command-line utilities."

LICENSE = "MIT"

# Pull in common base
require iot-gw-image-base.inc
# Developer user account (devel + passwordless sudo); not in prod image
require iotgw-dev-users.inc

# Image features for development
# NOTE: NOT using debug-tweaks (empty root password, insecure SSH) - secure-by-design
# Using tools-debug for gdb/strace, post-install-logging for debugging
IMAGE_FEATURES += " \
    tools-debug \
    post-install-logging \
    package-management \
"

# Core packages and developer tools
CORE_IMAGE_EXTRA_INSTALL += " \
    packagegroup-iot-gw-dev \
    packagegroup-core-buildessential \
    dtc \
    bridge-utils \
    avahi-daemon \
    tmux \
    btop \
    iotgw-dev-ssh-keys \
    iotgw-sudoers \
    ${@bb.utils.contains('DISTRO_FEATURES', 'opengl', 'mesa kmscube', '', d)} \
    ${@bb.utils.contains('IOTGW_ENABLE_TPM_SLB9672','1',' libtss2-tcti-device','',d)} \
    ${@bb.utils.contains('IOTGW_ENABLE_OTBR','1',' otbr-rpi5 otbr-webui','',d)} \
    ${@bb.utils.contains('IOTGW_ENABLE_BTF_CORE_DEV','1',' libbpf edge-bpf-tools','',d)} \
"

# Extra space for development artifacts
IMAGE_ROOTFS_EXTRA_SPACE = "1572864"

# The OTBR web UI (unauthenticated HTTP on :80) is a dev-only convenience: install
# it here and admit its port in the firewall at image time. Prod does neither.
IOTGW_IMAGE_OTBR_WEBUI = "1"
