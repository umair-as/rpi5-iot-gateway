SUMMARY = "eBPF bench tools: egress allowlist, activity capture, run-queue wait"
DESCRIPTION = "edge-netguard pins a cgroup/connect4 allowlist for systemd BPFProgram=, \
with a probe and a demo; edge-observe captures process, file and TCP activity; \
edge-schedwait measures per-thread run-queue wait, with a validator."
HOMEPAGE = "https://github.com/umair-as/edge-bpf-tools"
SECTION = "devel"
LICENSE = "MIT"
LIC_FILES_CHKSUM = "file://LICENSE;md5=13410be1caae14890d1c1a981fee4482"

SRC_URI = "git://github.com/umair-as/edge-bpf-tools.git;protocol=https;branch=main"
SRCREV = "bb5f332aea18de25c0e051baf57e223615d6bbb2"
PV = "1.0+git"

DEPENDS = "clang-native bpftool-native libbpf"

inherit pkgconfig

B = "${WORKDIR}/build"
COMPATIBLE_HOST = "aarch64.*-linux"

EXTRA_OEMAKE = " \
    O=${B} \
    BPF_CLANG=${STAGING_BINDIR_NATIVE}/clang \
    BPFTOOL=${STAGING_SBINDIR_NATIVE}/bpftool \
    BPF_ARCH=aarch64 SYSROOT= BPF_INCLUDEDIR=${STAGING_INCDIR} BPF_MULTIARCH= \
    BPF_DEBUG_PREFIX_MAP='${DEBUG_PREFIX_MAP}' \
    PREFIX=${prefix} BINDIR=${bindir} DATADIR=${datadir} DOCDIR=${docdir}/${BPN} \
"

do_compile() {
    oe_runmake -C ${S} all
}

do_install() {
    oe_runmake -C ${S} DESTDIR=${D} install
}

# The demo and the validator are bash scripts; the demo runs systemd-run.
RDEPENDS:${PN} = "bash bpftool systemd-extra-utils"
