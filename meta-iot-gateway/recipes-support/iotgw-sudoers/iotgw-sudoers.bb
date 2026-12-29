SUMMARY = "Sudoers configuration for IoT Gateway devel user"
DESCRIPTION = "Passwordless sudo for devel on dev and desktop images; the -prod package \
allows only reboot and power-off without the password."
HOMEPAGE = "https://github.com/umair-as/rpi5-iot-gateway"
LICENSE = "MIT"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/MIT;md5=0835ade698e0bcf8506ecda2f7b4f302"

SRC_URI = "file://devel file://20-iotgw-power"

PACKAGES =+ "${PN}-prod"

S = "${UNPACKDIR}"

# Depend on sudo to ensure /etc/sudoers.d exists
RDEPENDS:${PN} = "sudo"
RDEPENDS:${PN}-prod = "sudo"

do_install() {
    # Stage the sudoers snippets in datadir; final placement handled by ROOTFS_POSTPROCESS_COMMAND
    install -d ${D}${datadir}/${PN}
    install -m 0440 ${UNPACKDIR}/devel ${D}${datadir}/${PN}/devel
    install -m 0440 ${UNPACKDIR}/20-iotgw-power ${D}${datadir}/${PN}/20-iotgw-power
}

FILES:${PN} = "${datadir}/${PN}/devel"
FILES:${PN}-prod = "${datadir}/${PN}/20-iotgw-power"
