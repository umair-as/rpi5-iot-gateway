FILESEXTRAPATHS:prepend := "${THISDIR}/files:"

# Admin elevation lands in sysadm_t (SELinux ROLE/TYPE), see the file. sudo
# itself is built with SELinux by meta-selinux (enable-selinux) and with PAM
# whenever the pam distro feature is on.
SRC_URI:append:class-target = " file://10-iotgw-admin-selinux"

do_install:append:class-target() {
    install -d -m 0750 ${D}${sysconfdir}/sudoers.d
    install -m 0440 ${UNPACKDIR}/10-iotgw-admin-selinux \
        ${D}${sysconfdir}/sudoers.d/10-iotgw-admin-selinux
    # root gets no sudo rule. sudo does not authenticate a caller that is
    # already root, so a root SSH login (staff_t) could otherwise reach
    # sysadm_t with no password through the admin ROLE/TYPE path; root steps
    # up with newrole, which always asks for the password.
    sed -i '/^root[[:space:]]\+ALL[[:space:]]*=/d' ${D}${sysconfdir}/sudoers
    if grep -q '^root[[:space:]]' ${D}${sysconfdir}/sudoers; then
        bbfatal "sudoers still grants root a rule; root must elevate with newrole"
    fi
}

