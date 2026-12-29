SUMMARY = "IoT GW Base package group"
DESCRIPTION = "Base runtime packages and hardware tools common to all images"
LICENSE = "MIT"

inherit packagegroup

# Manual OTA workflow in use: rauc install <bundle-url>
# Keep ota-updater excluded unless periodic polling is explicitly required.
RDEPENDS:${PN} = " \
    packagegroup-iot-gw-utils \
    iotgw-bootstage \
    sudo \
    systemd-networkd \
    systemd-extra-utils \
    ota-certs \
    iotgw-boot-guard-bootfiles-update \
    ${@bb.utils.contains('IOTGW_ENABLE_PSTORE_PERSIST_EFFECTIVE','1',' iotgw-pstore-persist','',d)} \
    ${@bb.utils.contains('IOTGW_ENABLE_CRASH_DEBUG_DEV','1',' iotgw-crash-debug-sysctl','',d)} \
    ${@bb.utils.contains('IOTGW_ENABLE_SYSTEMD_HW_WATCHDOG','1',' iotgw-systemd-watchdog','',d)} \
    ${@bb.utils.contains('IOTGW_ENABLE_TPM','1',' cryptsetup iotgw-tpm-policy tpm-ops iotgw-tpm-health','',d)} \
    ${@bb.utils.contains('IOTGW_ENABLE_ENCRYPTED_STORE_DEV','1',' iotgw-encrypted-store','',d)} \
"

# Avoid allarch + dynamically renamed library deps (e.g., libgpiod -> libgpiod3)
# Pulling lib via tools keeps this allarch-safe.
