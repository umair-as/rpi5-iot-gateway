FILESEXTRAPATHS:prepend := "${THISDIR}/files:"

# The U-Boot bootloader backend needs fw_printenv/fw_setenv and the compiled
# environment at runtime.
RDEPENDS:${PN} += "u-boot-fw-utils u-boot-env"

SRC_URI:append = " \
    file://99-iotgw-rauc-slots.rules \
    file://rauc-tpm2-tcti.service.conf \
    file://de.pengutronix.rauc-iotgw.conf \
    file://rauc-hardening.service.conf \
    file://0001-nbd-load-TPM-2.0-handle-keys-through-the-provider.patch \
"

# rauc.inc has no PACKAGECONFIG[pkcs11]; use the meson option directly.
# pkcs11_engine defaults to true in 1.15.x and needs an OpenSSL engine; no
# streaming key mode here uses one.
EXTRA_OEMESON:append = " -Dpkcs11_engine=false"

do_install:append() {
    # Stable RAUC slot names (/dev/disk/by-rauc-slot/*), created at
    # udev-trigger time without waiting for udev-settle.
    install -d ${D}${sysconfdir}/udev/rules.d
    install -m 0644 ${UNPACKDIR}/99-iotgw-rauc-slots.rules \
        ${D}${sysconfdir}/udev/rules.d/99-iotgw-rauc-slots.rules

    # Restrict who may call the root RAUC service over D-Bus. meta-rauc's own
    # policy grants send_destination to context="default" - i.e. every local
    # process - to a root, unsandboxed installer. /etc/dbus-1/system.d is
    # included AFTER /usr/share/dbus-1/system.d by system.conf, so this file's
    # explicit <deny> revokes that grant. See the file header for why a
    # same-named replacement would NOT have worked.
    install -d ${D}${sysconfdir}/dbus-1/system.d
    install -m 0644 ${UNPACKDIR}/de.pengutronix.rauc-iotgw.conf \
        ${D}${sysconfdir}/dbus-1/system.d/de.pengutronix.rauc-iotgw.conf

    # Conservative unit sandboxing. Numbered above the TPM drop-in so ordering
    # is explicit rather than incidental.
    install -d ${D}${sysconfdir}/systemd/system/rauc.service.d
    install -m 0644 ${UNPACKDIR}/rauc-hardening.service.conf \
        ${D}${sysconfdir}/systemd/system/rauc.service.d/20-iotgw-hardening.conf

    if [ "${IOTGW_RAUC_STREAMING_KEY_MODE}" = "tpm" ]; then
        install -m 0644 ${UNPACKDIR}/rauc-tpm2-tcti.service.conf \
            ${D}${sysconfdir}/systemd/system/rauc.service.d/10-tpm2-tcti.conf
    fi
}

FILES:${PN}:append = " ${sysconfdir}/udev/rules.d/99-iotgw-rauc-slots.rules"
FILES:${PN}-service:append = " ${sysconfdir}/dbus-1/system.d/de.pengutronix.rauc-iotgw.conf \
                               ${sysconfdir}/systemd/system/rauc.service.d/20-iotgw-hardening.conf \
                             "
FILES:${PN}-service:append = "${@bb.utils.contains('IOTGW_RAUC_STREAMING_KEY_MODE', 'tpm', ' ${sysconfdir}/systemd/system/rauc.service.d/10-tpm2-tcti.conf', '', d)}"
RDEPENDS:${PN}-service:append = "${@bb.utils.contains('IOTGW_RAUC_STREAMING_KEY_MODE', 'tpm', ' tpm2-openssl', '', d)}"

# Keep RAUC available for D-Bus activation, but don't start it by default
SYSTEMD_AUTO_ENABLE:${PN}-service = "disable"
