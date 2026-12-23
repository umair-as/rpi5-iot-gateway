SUMMARY = "RAUC system configuration for A/B updates"
DESCRIPTION = "Installs RAUC system.conf and keyring for the device. Compatible string and keyring are parameterized."

HOMEPAGE = "https://github.com/umair-as/rpi5-iot-gateway"
LICENSE = "MIT"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/MIT;md5=0835ade698e0bcf8506ecda2f7b4f302"

inherit allarch

# do_install runs `openssl rehash` on the keyring dir. wrynose sanitizes the
# task PATH (no host /usr/bin), so provide openssl via the native sysroot
# rather than relying on a host binary.
DEPENDS += "openssl-native"

# Provide the virtual config RAUC expects
RPROVIDES:${PN} += "virtual-rauc-conf"
INHIBIT_DEFAULT_DEPS = "1"

FILESEXTRAPATHS:prepend := "${THISDIR}/files:"

SRC_URI += " \
    file://iotgw-system.conf \
"

S = "${UNPACKDIR}"

IOTGW_RAUC_STREAMING_KEY_MODE ?= "file"
IOTGW_RAUC_STREAMING_KEY_MODE_EFFECTIVE ?= "file"
IOTGW_RAUC_PKCS11_USES_TPM2 ?= "0"
IOTGW_RAUC_STREAMING_TLS_KEY = "${@{'pkcs11': d.getVar('IOTGW_RAUC_PKCS11_TLS_KEY') or '', 'tpm': d.getVar('IOTGW_OTA_TPM_KEY_URI') or ''}.get(d.getVar('IOTGW_RAUC_STREAMING_KEY_MODE_EFFECTIVE'), '/etc/ota/device.key')}"
IOTGW_RAUC_STREAMING_TLS_CERT = "${@d.getVar('IOTGW_OTA_TPM_CERT') if d.getVar('IOTGW_RAUC_STREAMING_KEY_MODE_EFFECTIVE') == 'tpm' else '/etc/ota/device.crt'}"
# Slot type of the two root slots. Runtime dm-verity: the slot receives the
# ext4+hash-tree image, which RAUC has to write as an opaque `raw` block image.
IOTGW_RAUC_ROOTFS_SLOT_TYPE = "raw"
# No encryption defaults are declared here. The single canonical decision and
# its crypt/verity mapping live in the distro include; this recipe reads the
# same IOTGW_RAUC_BUNDLE_FORMAT_EFFECTIVE the bundle producer reads, so the
# image and the bundles it is paired with cannot disagree about the posture.

# Bundle-signing PKI chain hygiene.
# IOTGW_RAUC_KEYRING_CERTS: space-separated list of Root CA cert files
#   installed into /etc/rauc/keyring.d/ and hashed via `openssl rehash`. The
#   [keyring] stanza renders as `directory=/etc/rauc/keyring.d/` so several
#   trust anchors (primary and backup Root) can be enumerated. Required: an
#   empty list fails do_install, as the device would have no trust anchor.
# IOTGW_RAUC_ALLOWED_SIGNER_CNS: semicolon-separated CN allowlist. Empty = no
#   restriction (dev). Set on prod images to fence off dev leaves.
# IOTGW_RAUC_CHECK_PURPOSE: OpenSSL X.509 purpose enforced on the bundle signer
#   chain (e.g. "codesign"). Empty disables the purpose check. Enable when
#   every signing leaf is issued from a CA template that sets
#   extendedKeyUsage = codeSigning.
IOTGW_RAUC_KEYRING_CERTS ?= ""
IOTGW_RAUC_ALLOWED_SIGNER_CNS ?= ""
IOTGW_RAUC_CHECK_PURPOSE ?= ""

do_install() {
    if [ "${IOTGW_RAUC_STREAMING_KEY_MODE_EFFECTIVE}" = "pkcs11" ] && [ "${IOTGW_RAUC_PKCS11_USES_TPM2}" = "1" ]; then
        case "${IOTGW_RAUC_STREAMING_TLS_KEY}" in
            *"module-path="*)
                echo "ERROR: TPM2 PKCS#11 streaming key URI must not include module-path when PKCS11_MODULE_PATH service env is used." >&2
                echo "       Current: ${IOTGW_RAUC_STREAMING_TLS_KEY}" >&2
                exit 1
                ;;
        esac
        case "${IOTGW_RAUC_STREAMING_TLS_KEY}" in
            *"pin-source=file:/etc/ota/pkcs11-pin"*|*"pin-value="*) ;;
            *)
                echo "ERROR: TPM2 PKCS#11 streaming key URI must include pin-source=file:/etc/ota/pkcs11-pin (preferred) or pin-value=<PIN>." >&2
                echo "       Current: ${IOTGW_RAUC_STREAMING_TLS_KEY}" >&2
                exit 1
                ;;
        esac
    fi

    case "${IOTGW_RAUC_STREAMING_KEY_MODE}" in
        file|tpm|pkcs11) ;;
        *) bbfatal "IOTGW_RAUC_STREAMING_KEY_MODE must be file, tpm or pkcs11, not '${IOTGW_RAUC_STREAMING_KEY_MODE}'." ;;
    esac

    # An image that asks for the TPM key but cannot use it would refuse every
    # streaming install, so stop here instead of falling back to the file key.
    if [ "${IOTGW_RAUC_STREAMING_KEY_MODE_EFFECTIVE}" = "tpm" ]; then
        if [ "${IOTGW_ENABLE_TPM_SLB9672}" != "1" ] || [ "${IOTGW_ENABLE_TPM_CRYPTO_PROVIDERS}" != "1" ]; then
            bbfatal "IOTGW_RAUC_STREAMING_KEY_MODE = \"tpm\" needs IOTGW_ENABLE_TPM_SLB9672 = \"1\" and IOTGW_ENABLE_TPM_CRYPTO_PROVIDERS = \"1\" (kas/tpm.yml)."
        fi
        if [ "${IOTGW_NEED_TPM_POLICY}" != "1" ]; then
            bbfatal "IOTGW_RAUC_STREAMING_KEY_MODE = \"tpm\" needs IOTGW_NEED_TPM_POLICY = \"1\": the ota user must be in the iotgwtpm group."
        fi
        # The SELinux policy lets RAUC read this file only.
        if [ "${IOTGW_RAUC_STREAMING_TLS_CERT}" != "/data/ota/certs/device-tpm.crt" ]; then
            bbfatal "RAUC TPM streaming needs IOTGW_OTA_TPM_CERT = \"/data/ota/certs/device-tpm.crt\", not '${IOTGW_RAUC_STREAMING_TLS_CERT}'."
        fi
        case "${IOTGW_RAUC_STREAMING_TLS_KEY}" in
            handle:0x*) ;;
            *) bbfatal "IOTGW_OTA_TPM_KEY_URI must be handle:0x<handle> for RAUC streaming, not '${IOTGW_RAUC_STREAMING_TLS_KEY}'." ;;
        esac
    fi

    install -d ${D}${sysconfdir}/rauc
    # Render system.conf from template using bundle-compatible
    sed -e "s|@COMPATIBLE@|${RAUC_BUNDLE_COMPATIBLE}|g" \
        -e "s|@TLS_KEY@|${IOTGW_RAUC_STREAMING_TLS_KEY}|g" \
        -e "s|@TLS_CERT@|${IOTGW_RAUC_STREAMING_TLS_CERT}|g" \
        -e "s|@ROOTFS_SLOT_TYPE@|${IOTGW_RAUC_ROOTFS_SLOT_TYPE}|g" \
        -e "s|@BUNDLE_FORMATS@|${IOTGW_RAUC_BUNDLE_FORMATS}|g" \
        ${UNPACKDIR}/iotgw-system.conf > ${D}${sysconfdir}/rauc/system.conf

    # Keyring locator: the Root CA certs are installed as a hashed directory.
    if [ -z "${IOTGW_RAUC_KEYRING_CERTS}" ]; then
        bbfatal "IOTGW_RAUC_KEYRING_CERTS is empty: list the RAUC Root CA cert(s) the device trusts in kas/local.yml (see docs/RAUC_PKI.md)."
    fi
    sed -i "s|@RAUC_KEYRING_LOCATOR@|directory=/etc/rauc/keyring.d/|g" \
        ${D}${sysconfdir}/rauc/system.conf

    # check-purpose: render only when non-empty; otherwise drop the token line.
    if [ -n "${IOTGW_RAUC_CHECK_PURPOSE}" ]; then
        sed -i "s|@RAUC_CHECK_PURPOSE_STANZA@|check-purpose=${IOTGW_RAUC_CHECK_PURPOSE}|g" \
            ${D}${sysconfdir}/rauc/system.conf
    else
        sed -i "/@RAUC_CHECK_PURPOSE_STANZA@/d" \
            ${D}${sysconfdir}/rauc/system.conf
    fi

    # allowed-signer-cns: render only when non-empty; otherwise drop the token line.
    if [ -n "${IOTGW_RAUC_ALLOWED_SIGNER_CNS}" ]; then
        sed -i "s|@RAUC_ALLOWED_SIGNER_CNS_STANZA@|allowed-signer-cns=${IOTGW_RAUC_ALLOWED_SIGNER_CNS}|g" \
            ${D}${sysconfdir}/rauc/system.conf
    else
        sed -i "/@RAUC_ALLOWED_SIGNER_CNS_STANZA@/d" \
            ${D}${sysconfdir}/rauc/system.conf
    fi

    # [encryption] — the device half of the crypt posture. Rendered whenever
    # encryption is on, which is the default; the verity opt-out leaves
    # system.conf without the stanza entirely.
    #
    # `key` is mandatory (rauc 1.15.2 src/bundle.c refuses an enveloped CMS
    # without one). `cert` is optional — src/signature.c:cms_decrypt() only
    # loads it `if (certfile)` and otherwise lets CMS_decrypt try the key
    # against every RecipientInfo — but is rendered when set so recipient
    # selection is deterministic on multi-recipient bundles.
    #
    # These are paths ON THE DEVICE. Neither file is built into the image:
    # ota-certs-provision installs them at runtime from /boot/iotgw/ota/ or
    # /data/ota/certs/. A freshly flashed device therefore cannot install a
    # crypt bundle until it has been provisioned. No private key is ever
    # staged into the rootfs here.
    if [ "${IOTGW_RAUC_BUNDLE_FORMAT_EFFECTIVE}" = "crypt" ]; then
        if [ -z "${IOTGW_RAUC_ENCRYPTION_KEY}" ]; then
            bbfatal "IOTGW_RAUC_ENCRYPTION_KEY is required when encrypted bundle mode is enabled."
        fi
        {
            echo ""
            echo "[encryption]"
            echo "key=${IOTGW_RAUC_ENCRYPTION_KEY}"
            if [ -n "${IOTGW_RAUC_ENCRYPTION_CERT}" ]; then
                echo "cert=${IOTGW_RAUC_ENCRYPTION_CERT}"
            fi
        } >> ${D}${sysconfdir}/rauc/system.conf
    fi

    # Device keyring deployment: install each cert from IOTGW_RAUC_KEYRING_CERTS
    # into /etc/rauc/keyring.d/ and produce OpenSSL hash-dir entries via
    # `openssl rehash`.
    install -d ${D}${sysconfdir}/rauc/keyring.d
    for cert in ${IOTGW_RAUC_KEYRING_CERTS}; do
        if [ ! -f "$cert" ]; then
            bbfatal "Keyring directory entry not found: $cert"
        fi
        install -m 0644 "$cert" ${D}${sysconfdir}/rauc/keyring.d/
    done
    if ! command -v openssl >/dev/null 2>&1; then
        bbfatal "openssl required on the build host to rehash /etc/rauc/keyring.d/."
    fi
    openssl rehash ${D}${sysconfdir}/rauc/keyring.d/ >/dev/null
}

do_install[vardeps] += "IOTGW_RAUC_BUNDLE_FORMAT_EFFECTIVE IOTGW_RAUC_ENCRYPTION_KEY IOTGW_RAUC_ENCRYPTION_CERT IOTGW_RAUC_BUNDLE_FORMATS"

# bundle-formats is an allowlist checked before anything else: plain bundles
# (no dm-verity on the bundle payload) are refused outright, and a crypt
# bundle is accepted only while this build produces crypt bundles.
IOTGW_RAUC_BUNDLE_FORMATS ?= "${@'verity crypt' if d.getVar('IOTGW_RAUC_BUNDLE_FORMAT_EFFECTIVE') == 'crypt' else 'verity'}"

FILES:${PN} = "${sysconfdir}/rauc/system.conf \
               ${sysconfdir}/rauc/keyring.d \
               ${sysconfdir}/rauc/keyring.d/*"

# ota-certs provisions the streaming TLS certificates referenced in system.conf
RDEPENDS:${PN} += "ota-certs iotgw-ota-user"
# The [handlers] pre-install guard named in system.conf.
RDEPENDS:${PN} += "iotgw-boot-guard"
