require recipes-kernel/linux/linux-iotgw-mainline-common.inc

# CVE exclusions
include recipes-kernel/linux/cve-exclusion.inc

LINUX_VERSION ?= "6.18.70"
KERNEL_VERSION_SANITY_SKIP = "1"

BRANCH ?= "linux-6.18.y"
KMETA = "kernel-meta"

# SRCREV_machine / SRCREV_meta / SRCREV_FORMAT live in
# linux-iotgw-mainline-common.inc with the rest of the shared kernel policy.

SRC_URI = " \
    git://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git;name=machine;branch=${BRANCH};protocol=https \
    git://git.yoctoproject.org/yocto-kernel-cache;type=kmeta;name=meta;branch=yocto-6.18;destsuffix=${KMETA};protocol=https \
"

# Split-FIT model: this recipe builds a plain arm64 Image and PUBLISHES the FIT
# input artifacts (linux.bin + linux_comp) via kernel-fit-extra-artifacts; the
# iotgw-fit-image recipe assembles and signs the FIT. See
# docs/FIT_BOOT_SIGNING.md.
KERNEL_IMAGETYPE = "Image"
KERNEL_CLASSES:append = " kernel-fit-extra-artifacts"

# FIT DTB trust roots — IOTGW_FIT_TRUST_* and the YK/SoftHSM key names default
# in the distro include (iotgw-common.inc), so the image-side FIT trust gate
# checks the same set this recipe injects. Flip the YK / SoftHSM gates on in
# kas/local.yml only when the corresponding key material is present.
#
# These control-DTB pubkeys let U-Boot's control FDT enforce FIT config
# signatures at runtime; they are injected into the deployed board DTBs here
# (this recipe owns the DTBs), independent of the FIT signing done by the
# iotgw-fit-image recipe with the same file key.

# fdt_add_pubkey lands in the native sysroot via the u-boot-tools bbappend and
# is used uniformly for all three trust roots; it writes the
# /signature/key-<name> node from the signing cert. u-boot-tools-native is
# declared explicitly in DEPENDS because do_deploy:append calls it from the
# native sysroot.
DEPENDS += "u-boot-tools-native"
UBOOT_FDT_ADD_PUBKEY ?= "${STAGING_BINDIR_NATIVE}/fdt_add_pubkey"

# Track the trusted certificates by content: a new key under the same name must
# rebuild the trust anchor.
def iotgw_fit_trust_certs(d):
    roots = (('IOTGW_FIT_TRUST_FILE_KEY', 'UBOOT_SIGN_KEYDIR', 'UBOOT_SIGN_KEYNAME'),
             ('IOTGW_FIT_TRUST_YK_KEY', 'IOTGW_FIT_YK_KEYDIR', 'IOTGW_FIT_YK_KEYNAME'),
             ('IOTGW_FIT_TRUST_SOFTHSM_KEY', 'IOTGW_FIT_SOFTHSM_KEYDIR', 'IOTGW_FIT_SOFTHSM_KEYNAME'))
    certs = ['%s/%s.crt' % (d.getVar(keydir), d.getVar(name))
             for trust, keydir, name in roots if d.getVar(trust) == '1' and d.getVar(keydir)]
    return ' '.join('%s:%s' % (c, os.path.exists(c)) for c in certs)
do_deploy[file-checksums] += "${@iotgw_fit_trust_certs(d)}"

# Raspberry Pi firmware passes a runtime-prepared DTB to U-Boot. Inject FIT
# public keys into the deployed firmware DTBs so U-Boot's control FDT exposes
# /signature and enforces FIT config signatures on target.
#
# Up to three trust roots can be injected side-by-side via the
# IOTGW_FIT_TRUST_* gates: file key (build-time signing), YubiKey-resident
# pubkey (production HSM signing), and SoftHSM pubkey (dev-only).
# /signature/required-mode is set to "any" only when more than one root is
# enabled. All gates off with UBOOT_SIGN_ENABLE=1 is fatal.
do_deploy:append() {
    if [ "${UBOOT_SIGN_ENABLE}" != "1" ]; then
        bbnote "FIT DTB key injection skipped: UBOOT_SIGN_ENABLE=${UBOOT_SIGN_ENABLE}"
        return
    fi

    trust_file="${IOTGW_FIT_TRUST_FILE_KEY}"
    trust_yk="${IOTGW_FIT_TRUST_YK_KEY}"
    trust_softhsm="${IOTGW_FIT_TRUST_SOFTHSM_KEY}"

    if [ "${trust_file}" != "1" ] && [ "${trust_yk}" != "1" ] && [ "${trust_softhsm}" != "1" ]; then
        bbfatal "FIT DTB trust misconfigured: all three of IOTGW_FIT_TRUST_FILE_KEY / IOTGW_FIT_TRUST_YK_KEY / IOTGW_FIT_TRUST_SOFTHSM_KEY are off with UBOOT_SIGN_ENABLE=1 — would brick the device. Enable at least one trust root."
    fi

    if [ "${trust_file}" = "1" ]; then
        if [ -z "${UBOOT_SIGN_KEYDIR}" ] || [ ! -d "${UBOOT_SIGN_KEYDIR}" ]; then
            bbwarn "FIT DTB file-key injection skipped: missing UBOOT_SIGN_KEYDIR='${UBOOT_SIGN_KEYDIR}'"
            trust_file="0"
        elif [ ! -f "${UBOOT_SIGN_KEYDIR}/${UBOOT_SIGN_KEYNAME}.crt" ]; then
            bbwarn "FIT DTB file-key injection skipped: missing ${UBOOT_SIGN_KEYDIR}/${UBOOT_SIGN_KEYNAME}.crt"
            trust_file="0"
        fi
    fi

    if [ "${trust_yk}" = "1" ]; then
        if [ -z "${IOTGW_FIT_YK_KEYDIR}" ] || [ ! -d "${IOTGW_FIT_YK_KEYDIR}" ]; then
            bbfatal "FIT DTB YK-key injection requires IOTGW_FIT_YK_KEYDIR pointing to a directory holding ${IOTGW_FIT_YK_KEYNAME}.crt (got: '${IOTGW_FIT_YK_KEYDIR}')"
        fi
        if [ ! -f "${IOTGW_FIT_YK_KEYDIR}/${IOTGW_FIT_YK_KEYNAME}.crt" ]; then
            bbfatal "FIT DTB YK-key injection requires public certificate at ${IOTGW_FIT_YK_KEYDIR}/${IOTGW_FIT_YK_KEYNAME}.crt — export with: ykman piv certificates export 9a <path>"
        fi
    fi

    if [ "${trust_softhsm}" = "1" ]; then
        if [ -z "${IOTGW_FIT_SOFTHSM_KEYDIR}" ] || [ ! -d "${IOTGW_FIT_SOFTHSM_KEYDIR}" ]; then
            bbfatal "FIT DTB SoftHSM-key injection requires IOTGW_FIT_SOFTHSM_KEYDIR pointing to a directory holding ${IOTGW_FIT_SOFTHSM_KEYNAME}.crt (got: '${IOTGW_FIT_SOFTHSM_KEYDIR}'). SoftHSM trust is dev-only — see docs/FIT_BOOT_SIGNING.md."
        fi
        if [ ! -f "${IOTGW_FIT_SOFTHSM_KEYDIR}/${IOTGW_FIT_SOFTHSM_KEYNAME}.crt" ]; then
            bbfatal "FIT DTB SoftHSM-key injection requires public certificate at ${IOTGW_FIT_SOFTHSM_KEYDIR}/${IOTGW_FIT_SOFTHSM_KEYNAME}.crt — see docs/FIT_BOOT_SIGNING.md for the SoftHSM provisioning runbook."
        fi
    fi

    if [ "${trust_file}" != "1" ] && [ "${trust_yk}" != "1" ] && [ "${trust_softhsm}" != "1" ]; then
        bbfatal "FIT DTB trust resolved to zero roots after validation — refusing to deploy unsigned-trust DTBs with UBOOT_SIGN_ENABLE=1"
    fi

    if [ ! -x "${UBOOT_FDT_ADD_PUBKEY}" ]; then
        bbfatal "fdt_add_pubkey not found at '${UBOOT_FDT_ADD_PUBKEY}' — ensure u-boot-tools-native installs it (see meta-iot-gateway/recipes-bsp/u-boot/u-boot-tools_%.bbappend)"
    fi

    # Count enabled trust roots without shell arithmetic expansion
    # ($((…)) is unsupported by BitBake's shell parser).
    case "${trust_file}-${trust_yk}-${trust_softhsm}" in
        1-1-1) trust_count=3 ;;
        1-1-0|1-0-1|0-1-1) trust_count=2 ;;
        1-0-0|0-1-0|0-0-1) trust_count=1 ;;
        *) trust_count=0 ;;
    esac

    deploy_dir="${DEPLOYDIR}"
    if [ -n "${KERNEL_DEPLOYSUBDIR}" ]; then
        deploy_dir="${DEPLOYDIR}/${KERNEL_DEPLOYSUBDIR}"
    fi

    if [ -z "${RPI_KERNEL_DEVICETREE}" ]; then
        bbwarn "FIT DTB key injection skipped: RPI_KERNEL_DEVICETREE is empty"
        return
    fi

    bbnote "FIT DTB trust roots: file=${trust_file} yk=${trust_yk} softhsm=${trust_softhsm} count=${trust_count} algo=${FIT_HASH_ALG},${FIT_SIGN_ALG}"

    for dtb in ${RPI_KERNEL_DEVICETREE}; do
        dtb_base="${dtb##*/}"
        dtb_path=""

        if [ -e "${deploy_dir}/${dtb_base}" ]; then
            dtb_path="${deploy_dir}/${dtb_base}"
        elif [ -e "${deploy_dir}/${dtb_base%.dtb}-${MACHINE}.dtb" ]; then
            dtb_path="${deploy_dir}/${dtb_base%.dtb}-${MACHINE}.dtb"
        else
            bbwarn "FIT DTB key injection: DTB '${dtb_base}' not found in ${deploy_dir}"
            continue
        fi

        if [ "${trust_file}" = "1" ]; then
            bbnote "Injecting file-key pubkey (${UBOOT_SIGN_KEYNAME}) into ${dtb_path}"
            ${UBOOT_FDT_ADD_PUBKEY} \
                -a "${FIT_HASH_ALG},${FIT_SIGN_ALG}" \
                -k "${UBOOT_SIGN_KEYDIR}" \
                -n "${UBOOT_SIGN_KEYNAME}" \
                -r conf \
                "${dtb_path}"
        fi

        if [ "${trust_yk}" = "1" ]; then
            bbnote "Injecting YK pubkey (${IOTGW_FIT_YK_KEYNAME}) into ${dtb_path}"
            ${UBOOT_FDT_ADD_PUBKEY} \
                -a "${FIT_HASH_ALG},${FIT_SIGN_ALG}" \
                -k "${IOTGW_FIT_YK_KEYDIR}" \
                -n "${IOTGW_FIT_YK_KEYNAME}" \
                -r conf \
                "${dtb_path}"
        fi

        if [ "${trust_softhsm}" = "1" ]; then
            bbnote "Injecting SoftHSM dev pubkey (${IOTGW_FIT_SOFTHSM_KEYNAME}) into ${dtb_path}"
            ${UBOOT_FDT_ADD_PUBKEY} \
                -a "${FIT_HASH_ALG},${FIT_SIGN_ALG}" \
                -k "${IOTGW_FIT_SOFTHSM_KEYDIR}" \
                -n "${IOTGW_FIT_SOFTHSM_KEYNAME}" \
                -r conf \
                "${dtb_path}"
        fi

        # required-mode = "any" lets a FIT signed by any one of multiple
        # required trust roots verify. Omitted for a single root, where
        # U-Boot's default semantics apply.
        if [ "${trust_count}" -gt 1 ]; then
            bbnote "Setting /signature/required-mode=any on ${dtb_path} (trust_count=${trust_count})"
            fdtput -t s "${dtb_path}" /signature required-mode any
        else
            bbnote "Single trust root (count=1) — leaving /signature/required-mode unset on ${dtb_path}"
        fi
    done
}
