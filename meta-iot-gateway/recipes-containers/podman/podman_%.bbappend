# Latest 5.8 patch release. The layer pins a 5.8.3-dev snapshot taken just
# after v5.8.2; v5.8.10 is the same branch plus its security and bug-fix
# releases (dependencies are vendored, so only the revision moves).
# The CVE-2026-57231 and CVE-2026-94603 patches are part of v5.8.10 and no
# longer apply.
# Remove this block once the layer's podman recipe reaches v5.8.10.
SRCREV = "eacf7fc89d8980899f687f53f657ae40e2597954"
PV = "5.8.10"
SRC_URI:remove = " \
    file://CVE-2026-57231.patch;patchdir=src/import \
    file://CVE-2026-94603-01.patch;patchdir=src/import \
    file://CVE-2026-94603-02.patch;patchdir=src/import \
"

# Containers run rootless as the iotgw-ctr principal from its user manager
# (iotgw-ctr-user); the rootful engine stays installed for administration
# from a root shell but no unit starts it: neither the system podman.socket
# API nor the per-user units (the recipe's SYSTEMD_SERVICE covers both, and
# an explicit enable is not undone by a preset).
SYSTEMD_AUTO_ENABLE:${PN} = "disable"

# netavark programs nftables directly (containers.conf firewall_driver), and the
# kernel has no legacy x_tables engine for the iptables tools to use.
RDEPENDS:${PN}:remove = "iptables"

# No docker compatibility shim: the `docker` wrapper script, its profile.d
# aliases and the user-tmpfiles entry that links a docker.sock into every
# user's runtime directory serve interactive use only, and the tmpfiles entry
# runs in every user manager, the container principal's included.
PODMAN_FEATURES = ""

# podman's own install target leaves the default seccomp profile in the
# source tree; ship it so the syscall allowlist can be read on the device
# (containers.conf seccomp_profile). Without the file podman applies the same
# profile from its binary, so this changes what is auditable, not what runs.
do_install:append() {
    profile=""
    for p in vendor/go.podman.io/common/pkg/seccomp/seccomp.json \
             vendor/github.com/containers/common/pkg/seccomp/seccomp.json; do
        if [ -f ${S}/src/import/$p ]; then
            profile=${S}/src/import/$p
            break
        fi
    done
    if [ -z "$profile" ]; then
        bbfatal "default seccomp profile not found in the podman source tree"
    fi
    install -d ${D}${datadir}/containers
    install -m 0644 $profile ${D}${datadir}/containers/seccomp.json
}

FILES:${PN} += "${datadir}/containers/seccomp.json"
