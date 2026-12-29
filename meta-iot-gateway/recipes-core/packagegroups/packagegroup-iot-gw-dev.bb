SUMMARY = "IoT GW Development package group"
DESCRIPTION = "Developer tooling layered on top of base/apps"
LICENSE = "MIT"

inherit packagegroup

# mosquitto: a deliberate MQTT test broker on dev and desktop, loopback only
# (mosquitto.conf) and confined (iotgw_mosquitto_t). listen-allowlist.txt
# admits it on those images only; the prod hygiene gate keeps it out of prod.
RDEPENDS:${PN} = " \
    nmap \
    iperf3 \
    packagegroup-iot-gw-devtools \
    packagegroup-core-buildessential \
    gdb \
    gdbserver \
    ltrace \
    valgrind \
    perf \
    htop \
    kernel-hardening-checker \
    ota-certs-devca \
    ota-updater \
    mosquitto \
    mosquitto-clients \
    ${@bb.utils.contains('IOTGW_ENABLE_TPM','1',' tpm2-tools tpm2-tss tpm2-pkcs11 tpm2-openssl tpm2-tss-engine','',d)} \
"

RDEPENDS:${PN}:append = "${@bb.utils.contains('IOTGW_ENABLE_OTBR','1',' iotgw-otbrctl','',d)}"
