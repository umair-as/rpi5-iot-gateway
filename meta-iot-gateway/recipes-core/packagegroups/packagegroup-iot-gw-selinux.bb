SUMMARY = "IoT GW SELinux MAC userspace"
DESCRIPTION = "What a running enforcing system needs: the policycoreutils that \
load the policy, label files and report state, the MCS reference policy with the \
iotgw module, and the /data relabel unit (iotgw-selinux-relabel). Installed in \
every image by iot-gw-image-base.inc. Policy editing and analysis tools come \
with packagegroup-iot-gw-admin. See docs/SELINUX.md."
LICENSE = "MIT"

inherit packagegroup

# refpolicy-mcs is the concrete provider selected by
# PREFERRED_PROVIDER_virtual/refpolicy in iotgw-common.inc; naming it here
# (not virtual/refpolicy) keeps the image from pulling a second variant.
# Listed one by one instead of packagegroup-selinux-minimal, which adds semodule,
# the first-boot autorelabel unit (the root is labelled at build time and
# read-only) and selinux-init (only checks that tools exist).
RDEPENDS:${PN} = " \
    libselinux-bin \
    policycoreutils-fixfiles \
    policycoreutils-loadpolicy \
    policycoreutils-secon \
    policycoreutils-sestatus \
    policycoreutils-setfiles \
    selinux-labeldev \
    refpolicy-mcs \
    iotgw-selinux-relabel \
"
