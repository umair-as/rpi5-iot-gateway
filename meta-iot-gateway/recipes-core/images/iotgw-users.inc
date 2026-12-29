# Central users/groups for IoT GW images (applied via extrausers in image recipe)

# One login policy for every image: the serial console and sudo take the account
# password, SSH takes only devel's key (iotgw-sshd-hardening, iotgw-ssh-keys).
# No password by default: "*" matches nothing. The hashes come from
# kas/local.yml (gitignored, scripts/set-image-password.sh); a hash in this file
# would be public. Prod refuses to build without them (iotgw-rootfs.bbclass).
IOTGW_ROOT_PASSWORD_HASH ?= "*"
IOTGW_DEVEL_PASSWORD_HASH ?= "*"

# Supplementary groups of devel. Prod sets a shorter list.
IOTGW_DEVEL_GROUPS ?= "sudo,dialout,netdev,plugdev,video,render,input,podman,gpio,i2c,spi"

# EXTRA_USERS_PARAMS is expanded by a shell inside extrausers.bbclass before
# usermod sees it, which would delete every "$6", "$salt" and "$hash" of a crypt
# hash. Escaping here lets kas/local.yml carry the hash exactly as
# `openssl passwd -6` prints it; an already escaped value is accepted too.
def iotgw_password_field(d, var):
    return (d.getVar(var) or '*').replace('\\$', '$').replace('$', '\\$')

EXTRA_USERS_PARAMS:append = " \
    usermod -p '${@iotgw_password_field(d, 'IOTGW_ROOT_PASSWORD_HASH')}' root; \
    groupadd -f -r sudo; \
    groupadd -f -g 983 netdev; \
    groupadd -f -g 981 podman; \
    groupadd -f -g 990 gpio; \
    groupadd -f -g 992 i2c; \
    groupadd -f -g 991 spi; \
    groupadd -f -g 998 ota; \
    groupadd -f -g 986 systemd-timesync; \
    useradd -r -u 991 -g systemd-timesync -d / -s /sbin/nologin systemd-timesync; \
"

# Primary group first: useradd-staticids rewrites this useradd to --gid 1000
# from the distro tables, and useradd creates no group when given one.
EXTRA_USERS_PARAMS:append = " \
    groupadd -f -g 1000 devel; \
    useradd -u 1000 -g 1000 -K PASS_MAX_DAYS=99999 -d /home/devel -m -s /bin/bash -G ${IOTGW_DEVEL_GROUPS} devel; \
    usermod -p '${@iotgw_password_field(d, 'IOTGW_DEVEL_PASSWORD_HASH')}' devel; \
"

# Desktop profile: add wayland group membership for devel (Weston/Wayland)
EXTRA_USERS_PARAMS:append:desktop = " \
    groupadd -f -g 975 wayland; \
    usermod -a -G wayland devel; \
"

# Subordinate UID/GID ranges are part of the /data format like the IDs in the
# tables: a rootless container store maps container IDs onto them, so they must
# not move between images. useradd allocates them in creation order, which
# differs per image, so the files are written here. Two principals may run
# rootless containers: the container service account and devel. The blocks are disjoint and clear of every login and
# system ID.
IOTGW_SUBID_CTR = "iotgw-ctr:${IOTGW_CTR_SUBID_START}:${IOTGW_CTR_SUBID_COUNT}"
IOTGW_SUBID_DEVEL = "devel:100000:65536"
iotgw_rootfs_subids() {
    for f in subuid subgid; do
        printf '%s\n' "${IOTGW_SUBID_CTR}" > ${IMAGE_ROOTFS}${sysconfdir}/$f
        if grep -q '^devel:' ${IMAGE_ROOTFS}${sysconfdir}/passwd; then
            printf '%s\n' "${IOTGW_SUBID_DEVEL}" >> ${IMAGE_ROOTFS}${sysconfdir}/$f
        fi
        chmod 0644 ${IMAGE_ROOTFS}${sysconfdir}/$f
    done
}
ROOTFS_POSTPROCESS_COMMAND:append = " iotgw_rootfs_subids;"
