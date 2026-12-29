---
paths:
  - "meta-iot-gateway/**"
  - "kas/**"
  - "patches/**"
  - "rpi5.yml"
---

# Yocto/BitBake Patterns

## BitBake Shell-Parser Limits

BitBake's shell parser does **not** support POSIX arithmetic expansion
`$((…))` in recipe shell snippets — parsing fails with
`NotImplementedError: $((`. Use `case` patterns or `expr` to
count/increment.

## Deploy-Artifact Mutations Live Only in DEPLOYDIR

When a recipe mutates deploy artifacts in `do_deploy:append`, each
kernel/u-boot rebuild starts from a fresh artifact in the build dir;
mutations exist only in `DEPLOYDIR`. No cleanup of previous-run residue
is needed.

## BitBake failure triage

Validate progressively — `make parse` first, then the affected recipe's
task, then the image (AGENTS.md, "Working economically"). Extract the
first causal error from the task log; don't paste whole build logs.

```bash
# Task log for a failing recipe
find build/tmp/work -path "*/<recipe>/*/temp/log.do_<task>" | head -1

# Variable inspection (cheap; not blocked by the FIT signing guard)
. scripts/env.sh && kas shell kas/local.yml -c "bitbake-getvar -r <recipe> <VAR>"

# Who provides / who appends
. scripts/env.sh && kas shell kas/local.yml -c "bitbake-layers show-recipes <recipe>"
. scripts/env.sh && kas shell kas/local.yml -c "bitbake-layers show-appends | grep -i <recipe>"

# Re-run one task
. scripts/env.sh && kas shell kas/local.yml -c "bitbake <recipe> -c <task> -f"
```

| Error | Likely cause |
|---|---|
| `Nothing PROVIDES` | Missing `DEPENDS`, or the layer isn't in the kas composition |
| `do_fetch failed` | Bad URI, no network, or wrong `SRCREV` |
| `QA Issue: -dev contains` | Missing `RDEPENDS` or `FILES` entries |
| `multiple providers` | Need `PREFERRED_PROVIDER` in distro/machine conf |
| `do_patch failed` | Patch base doesn't match current `SRCREV` — regenerate, don't rebase hunks |
| `Missing Upstream-Status in patch` | `patch-status` QA gate; add the header |
| `NotImplementedError: $((` | BitBake shell-parser limit — see top of this file |
| `u-boot:do_configure` fails | FIT signing guard: no operator key in `kas/local.yml` |
| Taskhash / sstate mismatch | Usually a patch-header edit (see below); `-c cleansstate` only as a last resort |
| Upstream layers appear at repo root | A bare `kas shell` without `. scripts/env.sh` — see AGENTS.md |
| `abort()ing pseudo client`, `died with SIGABRT` | Stale pseudo DB — see below |
| `disk space monitor action is "STOPTASKS"` (or `"HALT"`), no task failed | Build host low on space: the preceding `WARNING: The free space of <dir>` names the directory. Floors are in `rpi5.yml` `BB_DISKMON_DIRS`. Free space, then rerun; nothing in the recipes is wrong |

### Pseudo abort after an unclean shutdown

A task dying with `SIGABRT` on an innocuous command (`rm -rf …`) is
usually not that command failing. Check the recipe's `pseudo/pseudo.log`
for `inode mismatch` or `path mismatch`:

```
inode mismatch: '…/packages-split' ino 16649370 in db, 4195813 in request.
```

Pseudo's database still holds inodes from an earlier run while the files
on disk were recreated with different ones, so its server aborts the
client. It means a previous build died mid-task — OOM kill, reboot,
killed cooker — not that anything in the recipe is wrong.

Fix: `bitbake <recipe> -c clean`. That drops the WORKDIR **and** the
poisoned pseudo DB while leaving the sstate cache intact, so the rebuild
usually restores from sstate rather than recompiling. Reach for
`-c cleansstate` only if the clean rebuild fails too — on a kernel it
costs a full compile.

## Rootfs provenance: who installs a file, and why

Answer both questions before removing, forbidding (`IOTGW_PROD_FORBIDDEN_PATHS`)
or accepting a file in an image; every unexplained file is size and attack
surface. Run the bitbake tools through kas (`. scripts/env.sh && kas shell
kas/local.yml -c "…"`); pkgdata exists only after a build has packaged the
recipe.

**Who installs it** (file → package → recipe → layer):

```bash
oe-pkgdata-util find-path /usr/bin/<file>        # file -> package
oe-pkgdata-util lookup-recipe <package>          # package -> recipe
bitbake-layers show-recipes <recipe>             # recipe -> layer
bitbake-layers show-appends | grep <recipe>      # and who appends to it
```

`find-path` misses files placed by `update-alternatives`: search the suffixed
name (`pidof.procps`, `pidof.sysvinit`). Still nothing → postinst or a
runtime writer; grep the layers.

**Why it is installed**, cheapest first:

1. `bitbake-getvar -r <image> IMAGE_INSTALL` — listed directly?
2. Buildhistory (enabled in `rpi5.yml`, committed per build) records the
   resolved runtime graph per image under
   `build/buildhistory/images/raspberrypi5/glibc/<image>/`:
   ```bash
   grep -- '-> "<package>"' depends.dot          # who RDEPENDS on it
   grep <package> installed-package-sizes.txt    # what it costs
   ```
   Dashed edges are automatic shared-library dependencies; solid edges are
   explicit `RDEPENDS`/`RRECOMMENDS`. Per-package metadata is in
   `build/buildhistory/packages/<arch>/<recipe>/<package>/latest`.
   Packagegroups: `bitbake-getvar -r <pg> RDEPENDS:<pg>`.
3. Distro/machine hooks: `MACHINE_EXTRA_RDEPENDS`/`_RRECOMMENDS`,
   `DISTRO_EXTRA_RDEPENDS`/`_RRECOMMENDS`, and `IMAGE_FEATURES` (mapped to
   packages in `core-image.bbclass`).
4. Build-time chain: `bitbake -g <image>` then
   `oe-depends-dot -k <recipe> -w task-depends.dot`. A build dependency
   reaches the image only through the shared-library packages it produces.

Between two builds, `buildhistory-diff` lists what entered or left each image;
read it before a release, not only the size total.

## File Paths

Always use variables, never hardcode:

| Variable | Expands To |
|----------|------------|
| `${bindir}` | /usr/bin |
| `${sbindir}` | /usr/sbin |
| `${libdir}` | /usr/lib or /usr/lib64 |
| `${sysconfdir}` | /etc |
| `${datadir}` | /usr/share |
| `${systemd_system_unitdir}` | /usr/lib/systemd/system (usrmerge) |

## License Checksums

Generate with:

```bash
md5sum LICENSE
# or for specific lines
head -n 20 LICENSE | md5sum
```

Format: `file://LICENSE;md5=<hash>` or `file://LICENSE;beginline=1;endline=20;md5=<hash>`

## SRCREV Pinning

```bash
# Get current HEAD
git ls-remote https://github.com/user/repo.git HEAD

# In recipe
SRCREV = "abc123def456..."  # Full 40-char SHA
PV = "1.0.0+git"            # packaging appends the revision itself
```

Since Yocto 4.3, packaging appends the source revision to `PKGV` on its own
when `PKGV` (normally inherited from `PV`) contains a `+`, and `SRCPV`
defaults to empty, so `${SRCPV}` in `PV` is a no-op. Keep the `+git`. Do not set
`SRCPV` yourself: a populated `SRCPV` puts the revision into the version twice
(`6.18.59+git0+<rev>_<meta>+<rev>_<meta>`).

## Changing an upstream recipe: append, don't copy

A copied `.bb` stops receiving upstream fixes the day it is copied. In order
of preference:

1. `.bbappend` for patches, `PACKAGECONFIG`, `CVE_STATUS`, files, small task
   additions.
2. Configuration fragments for Kconfig-based recipes: kernel `.cfg` in
   `SRC_URI`, U-Boot `.cfg` (merged by oe-core's `u-boot-configure.inc`).
3. A full copy only when an append cannot do it. Document why and its
   removal condition in the recipe header. At each pin move, list copies with
   `bitbake-layers show-overlayed`, compare the recipe and its supporting
   files with upstream, and remove the copy once upstream provides the
   required behaviour. A matching version alone does not prove that: patches,
   configuration and CVE metadata can still differ.

## Moving layer pins

Measure first (`docs/SSTATE_SHARING.md`), then check, per layer moved:

- **Dangling appends are fatal** since 5.2 (`BB_DANGLINGAPPENDS_WARNONLY` is
  gone). A version-pinned `foo_1.2.bbappend` fails parse when upstream moves
  to 1.3.
- **`%` appends survive a version bump silently.** Re-check every patch and
  version-bound `CVE_STATUS` they carry against the new version.
- **A same-named CVE patch upstream is not proof of the same fix.** Diff it
  against ours and read the CVE record before dropping ours; upstream has
  shipped a patch tagged with a CVE ID that fixes different code.
- **Use the kernel-cache branch that matches the kernel series**
  (`yocto-kernel-cache;type=kmeta;branch=yocto-X.Y` for an X.Y kernel) unless
  another has been explicitly validated. In this distro's composition
  meta-virtualization's `linux-%.bbappend` adds kernel-cache features
  (containers, SELinux, vswitch). It does so when `DISTRO_FEATURES` has
  `virtualization`, `SKIP_META_VIRT_KERNEL_INCLUDE` is unset and a
  series-specific include exists, so changing the cache needs a complete
  final-`.config` comparison.

## Configuration fragments (`OE_FRAGMENTS`)

- `addfragments` runs in `bitbake.conf` after `local.conf` and **before** the
  machine and distro confs. An `OE_FRAGMENTS` assignment made after that
  point (a distro conf or include) still sets the variable but does not load
  any fragment. Set it in `local.conf` or a file it includes (kas
  `local_conf_header`; kas has no fragments key).
- Names are `<collection>/<path>`: `core/yocto/sbom-cve-check`. An unknown
  name is fatal, but only if it is evaluated.
- Fragments are parsed after `local.conf`; normal BitBake assignment and
  override rules apply (a fragment's `?=` does not beat an earlier `=`). The
  upstream `core/yocto/sbom-cve-check` fragment hard-assigns the CVE database
  SRCREVs to `AUTOREV`, which would replace this distro's weak database
  defaults; that is why `kas/cve.yml` enables the scanner directly instead.
- Fragment metadata: `BB_CONF_FRAGMENT_SUMMARY`, `BB_CONF_FRAGMENT_DESCRIPTION`.

## do_install Pattern

```bitbake
do_install() {
    install -d ${D}${bindir}
    install -m 0755 ${B}/myapp ${D}${bindir}/myapp
    
    install -d ${D}${sysconfdir}
    install -m 0644 ${UNPACKDIR}/myapp.conf ${D}${sysconfdir}/
    
    install -d ${D}${systemd_system_unitdir}
    install -m 0644 ${UNPACKDIR}/myapp.service ${D}${systemd_system_unitdir}/
}
```

## FILES Variable

```bitbake
FILES:${PN} += "${sysconfdir}/myapp.conf"
FILES:${PN}-dev += "${includedir}/*.h"
```

## PACKAGECONFIG Best Practice

```bitbake
# Define all options
PACKAGECONFIG ??= "ssl"
PACKAGECONFIG[ssl] = "--with-ssl,--without-ssl,openssl"
PACKAGECONFIG[debug] = "--enable-debug,--disable-debug"

# Enable in local.conf or image
PACKAGECONFIG:append:pn-myapp = " debug"
```

## Cross-recipe identity (USERADD_PARAM / supplementary groups)

**Don't** put `--groups <X>` in `USERADD_PARAM` when `<X>` is created by a
*different* recipe in this layer. Rootfs assembly doesn't guarantee recipe
B's `groupadd` runs before recipe A's `useradd --groups <B-group>`. When
the ordering loses the race, `useradd` fails *atomically* — recipe A's
primary user AND group both vanish from the image.

Safe `--groups` uses: base-passwd groups that land in `/etc/group` very
early — `dialout`, `tty`, `audio`, `video`, `kvm`, `render`, `disk`,
`wheel`, `root`. Anything else is project-owned and must be handled via
the reconciler.

**Do** declare cross-recipe supplementary memberships via
`IOTGW_ROOTFS_SUPPLEMENTARY_GROUPS` in `meta-iot-gateway/conf/distro/include/iotgw-common.inc`
(or wherever the feature gate lives). The hook in
`meta-iot-gateway/classes/iotgw-rootfs.bbclass` mutates `/etc/group`
at `ROOTFS_POSTPROCESS_COMMAND` time, after all `useradd`/`groupadd`
processing has completed. Race-safe, deterministic.

```bitbake
# iotgw-common.inc — gated example
IOTGW_ROOTFS_SUPPLEMENTARY_GROUPS += "${@'ota:iotgwtpm' if (... gate ...) else ''}"
```

The reconciler `bbfatal`s if a declared user or group is absent from the
staged rootfs — if the feature gate asked for the membership but either
side wasn't pulled in via `RDEPENDS`, the image is internally inconsistent
and we want a loud build failure, not a silent skip.

**Do not** use `pkg_postinst_ontarget:${PN}` for cross-recipe identity work,
and **do not** use the `pkg_postinst:${PN}() { if [ -n "$D" ]; then exit 0; fi … }`
pattern in this layer. The prod image set does not ship
`run-postinsts.service`, so deferral via either of those paths silently
fails — the body never runs on target. Always use the rootfs-postprocess
mechanism instead.
