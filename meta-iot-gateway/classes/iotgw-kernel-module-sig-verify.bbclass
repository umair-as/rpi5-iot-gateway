# Verify that kernel modules carry a signature trailer -- after do_install AND
# again on what actually gets packaged. VERIFIES; it never signs.
#
# Inherited by the kernel (linux-iotgw-mainline-common.inc) and, through
# iotgw-kernel-module-signing.bbclass, by out-of-tree module recipes. This
# distro runs CONFIG_MODULE_SIG_FORCE=y, so an unsigned module installs fine
# and then fails to load with EKEYREJECTED. Nothing else in the build notices.
#
# WHY A SECOND, POST-STRIP CHECK
# The oe-core backport carried in rpi5.yml (patches/openembedded-core/, YOCTO
# #12927) changed the packaging flow for signed modules. Before, do_package
# SKIPPED stripping them, so the signature made at modules_install survived
# untouched. Now it strips them -- which drops the appended signature -- and
# kernel-module-split's post_strip_kernel_modules_signing re-signs them in
# ${PKGD} via `make modules_sign`. A do_install-time check can no longer vouch
# for the shipped file: it inspects a module that is about to be rewritten.
#
# The re-sign has two silent-failure paths:
#   - it is conditional on MODULES, MODULE_SIG and MODULE_SIG_ALL all reading
#     "y" from ${KBUILD_OUTPUT}/.config, and off under MODULE_COMPRESS_ALL. If
#     any read comes back different, the modules are stripped and simply not
#     re-signed;
#   - for out-of-tree modules it runs `modules_sign M=${S}`, and
#     scripts/Makefile.modinst ends cmd_sign with `$(if $(KBUILD_EXTMOD),||
#     true)`, so a missing key or a wrong M= directory is swallowed.
# Either way the result is stripped, unsigned modules in a green build. This
# check runs after the re-sign, on ${PKGD}, and fails the task instead.
#
# Only uncompressed *.ko files are checked. This distro does not set
# CONFIG_MODULE_COMPRESS; if that changes, compressed modules keep their
# modules_install signature (upstream 3483d02934) and would need a different
# check.
#
# .debug/ is skipped: do_package puts the split debug symbols there under the
# same *.ko names. They are never signed and never loaded.

# A signed module ends with EXACTLY this 28-byte trailer (27 chars + newline).
IOTGW_MODULE_SIG_MAGIC ?= "~Module signature appended~"

# iotgw_check_module_signatures <dir> <stage> <require-modules: 0|1>
iotgw_check_module_signatures() {
    dir="$1"
    stage="$2"
    require="$3"
    found=0
    unsigned=""
    for ko in $(find "$dir" -type f -name '*.ko' -not -path '*/.debug/*'); do
        found=$(expr $found + 1)
        # Compare at the exact offset rather than grepping a window near EOF:
        # a substring search would also pass on a module that merely CONTAINS
        # the text somewhere in its tail, which proves proximity, not a
        # well-formed signature.
        if [ "$(tail -c 28 "$ko" | tr -d '\n')" != "${IOTGW_MODULE_SIG_MAGIC}" ]; then
            unsigned="$unsigned $ko"
        fi
    done

    if [ "$found" -eq 0 ]; then
        if [ "$require" = "1" ]; then
            bbfatal "module signature check ($stage): no .ko files found under $dir." \
                    "Either the module did not build or its install path changed;" \
                    "passing silently here would ship an unusable package."
        fi
        bbnote "module signature check ($stage): no .ko files under $dir"
        return 0
    fi

    if [ -n "$unsigned" ]; then
        bbfatal "module signature check ($stage): UNSIGNED module(s):$unsigned" \
                "This kernel runs CONFIG_MODULE_SIG_FORCE=y, so these would" \
                "install correctly and then fail to load with EKEYREJECTED." \
                "At do_install: check that the recipe routes through" \
                "modules_install. At do_package: the post-strip re-sign" \
                "(post_strip_kernel_modules_signing) did not sign them -- check" \
                "the signing key in STAGING_KERNEL_BUILDDIR/certs and, for an" \
                "out-of-tree module, that M=\${S} is the module directory."
    fi

    bbnote "module signature check ($stage): $found module(s) carry a signature trailer"
}

iotgw_verify_packaged_module_signatures() {
    iotgw_check_module_signatures "${PKGD}${nonarch_base_libdir}/modules" "do_package, post-strip" 0
}

# :append puts this after every PACKAGESPLITFUNCS entry, including the
# re-sign that kernel-module-split prepends with =+. ${PKGD} is still intact
# at that point: populate_packages copies out of it, it does not consume it.
PACKAGESPLITFUNCS:append = " iotgw_verify_packaged_module_signatures"

do_package[vardeps] += "IOTGW_MODULE_SIG_MAGIC"
