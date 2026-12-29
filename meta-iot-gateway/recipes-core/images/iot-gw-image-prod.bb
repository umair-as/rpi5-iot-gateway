SUMMARY = "IoT GW Production Image (Raspberry Pi 5)"
DESCRIPTION = "Production-focused image with essential services and no development/debug extras."

LICENSE = "MIT"

# Pull in common base
require iot-gw-image-base.inc

# Production metadata policy: do not expose build host identifier in /etc/buildinfo.
IOTGW_BUILDINFO_INCLUDE_BUILD_SYS = "0"

# Lean image features suitable for production
IMAGE_FEATURES += " \
    ssh-server-openssh \
"

# SSH server and SFTP (what scp to the device uses), no SSH client or scp binary.
FEATURE_PACKAGES_ssh-server-openssh = "openssh-sshd openssh-sftp-server"

# Diagnostic tools stay out of prod: size and attack surface.
IOTGW_IMAGE_ADMIN_TOOLS = "0"

# Core functionality only
CORE_IMAGE_EXTRA_INSTALL += " \
    packagegroup-iot-gw-prod \
    iotgw-sudoers-prod \
    ${@bb.utils.contains('IOTGW_ENABLE_OTBR','1',' otbr-rpi5','',d)} \
"

# Keep image smaller by avoiding extra free space
IMAGE_ROOTFS_EXTRA_SPACE = "524288"

# Production U-Boot posture (surface_reduce fit_enforce watchdog
# appliance_lockdown) is NOT set here. IOTGW_UBOOT_FEATURES is read by the
# u-boot and bootfiles recipes from the global datastore (local.conf), and an
# assignment in this image recipe is visible to this recipe alone: it would
# make the image's own check tautological while U-Boot is built without the
# lockdown. kas/prod-hardening.yml appends appliance_lockdown globally;
# the prod hygiene gate (iotgw-rootfs.bbclass) reads the same global value
# and fails the build when the token is missing.

# Production policy: lock audit rules after load (reboot required to change).
IOTGW_AUDIT_RULE_IMMUTABLE = "2"

# Fail the build on dev-only packages, drop-ins, ports, kernel fragments or a
# U-Boot without the lockdown (iotgw-rootfs.bbclass).
IOTGW_PROD_HYGIENE_GATE = "1"

# devel administers prod: SSH with its key, or the serial console with its
# password. sudo asks for the password except for reboot and power-off
# (iotgw-sudoers-prod); rauc install goes over D-Bus and needs no sudo. No
# hardware, capture or container groups.
IOTGW_DEVEL_GROUPS = "sudo,systemd-journal"

# Password login is for the serial console. No login prompt on the HDMI terminals.
iotgw_rootfs_prod_no_vt_getty() {
    install -d ${IMAGE_ROOTFS}${sysconfdir}/systemd/system
    ln -snf /dev/null ${IMAGE_ROOTFS}${sysconfdir}/systemd/system/getty@.service
    rm -f ${IMAGE_ROOTFS}${sysconfdir}/systemd/system/getty.target.wants/*getty@tty[0-9]*.service
}
ROOTFS_POSTPROCESS_COMMAND:append = " iotgw_rootfs_prod_no_vt_getty;"

# The device loads the compiled policy from /etc/selinux. The module store and
# the .pp files only serve semodule, which prod does not ship. Runs after
# iotgw_rootfs_selinux_permissive_gate, which reads the store.
iotgw_rootfs_prod_drop_policy_store() {
    ls ${IMAGE_ROOTFS}${sysconfdir}/selinux/*/policy/policy.* >/dev/null 2>&1 || \
        bbfatal "SELinux: no compiled policy in the prod rootfs"
    rm -rf ${IMAGE_ROOTFS}${localstatedir}/lib/selinux ${IMAGE_ROOTFS}${datadir}/selinux
}
ROOTFS_POSTPROCESS_COMMAND:append = " iotgw_rootfs_prod_drop_policy_store;"
