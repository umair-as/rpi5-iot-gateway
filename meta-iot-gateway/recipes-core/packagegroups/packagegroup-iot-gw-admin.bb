SUMMARY = "IoT GW administrator and diagnostic tools"
DESCRIPTION = "Tools for an administrator shell on the device: hardening audit, \
SELinux policy analysis, GPIO/I2C/SPI and EEPROM tools, file transfer and \
tracing helpers. Installed when the image sets IOTGW_IMAGE_ADMIN_TOOLS = 1. \
Prod leaves them out."

LICENSE = "MIT"

inherit packagegroup

# Avoid allarch due to dynamic package renames across arches
PACKAGE_ARCH = "${MACHINE_ARCH}"

# From meta-selinux's packagegroup-core-selinux, without the sandbox (setuid
# seunshare), the GUI, the D-Bus service and helpers nobody uses here.
IOTGW_SELINUX_ADMIN_TOOLS = " \
    auditd \
    checkpolicy \
    policycoreutils-hll \
    policycoreutils-newrole \
    policycoreutils-semodule \
    policycoreutils-setsebool \
    selinux-python-audit2allow \
    selinux-python-semanage \
    selinux-python-sepolicy \
    semodule-utils-semodule-expand \
    semodule-utils-semodule-link \
    semodule-utils-semodule-package \
    setools \
    setools-console \
"

RDEPENDS:${PN} = " \
    ${IOTGW_SELINUX_ADMIN_TOOLS} \
    packagegroup-iot-gw-apps-database \
    packagegroup-iot-gw-containers-ops \
    packagegroup-iot-gw-hwtools \
    iputils-tracepath \
    linuxptp \
    lynis \
    patch \
    rsync \
    sysstat \
    systemd-analyze \
    traceroute \
    unzip \
    wget \
    zip \
"
