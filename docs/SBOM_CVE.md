# SBOM & CVE Scanning — Field Guide

How this repo generates a software bill of materials and CVE report for an
image, how to read them, and how to turn a scanner row into a defensible
engineering disposition. For carrying a kernel fix as a backport patch, see
[Kernel CVE Patch — Field Guide](KERNEL_CVE_PATCH.md); this page is the
image-wide scanning + userspace-triage companion.

---

## What it is

Scanning runs `sbom-cve-check` (bootlin) over the image's SPDX 3.0 graph:

- `kas/cve.yml` is an additive overlay that enables `create-spdx` +
  `sbom-cve-check` and sets `SPDX_INCLUDE_VEX = "all"`, so `CVE_STATUS`
  dispositions flow into the report as VEX.
- The scanner databases (NVD-FKIE and CVE-List-V5) are **pinned by SRCREV** in
  `meta-iot-gateway/conf/distro/include/iotgw-cve-db.inc` and fetched with auto-update disabled — a scan is reproducible
  with respect to database content. "Reproducible" is not "current": the pinned
  database has a deliberate age; refresh it on a policy cadence — procedure and
  traps in §"Refreshing the pin" below.
- The custom kernel recipe normalises `CVE_PRODUCT = "linux_kernel"` /
  `CVE_VERSION = "${LINUX_VERSION}"`, which keeps the kernel from flooding the
  report with CPE mismatches.
- The overlay sets `SPDX_INCLUDE_COMPILED_SOURCES` for the kernel. A kernel row
  closed as `Source code not compiled by config` is only as good as the module
  source lists: run the blind-spot check in `docs/KERNEL_CVE_APPLICABILITY.md` on
  the same build first. If any module has an empty list, treat those rows as wrong.

> **Without the YOCTO #12927 backport, a compiled-source SPDX of this kernel is
> vmlinux-only.** When kernel modules are signed, debug-source
> capture is skipped for them during packaging: the packaging step returns
> early for a signed module so it is not stripped, and that same early return
> also skips source extraction — which is read-only and would have been safe.
> Every `.ko` therefore carries an **empty** source list while `vmlinux`
> carries all of them.
>
> Nothing in the output marks the gap. The modules are present as entries, just
> with no sources, so any consumer reading "compiled sources" from this data
> sees a built-in-only kernel and concludes that no module code is built.
> `--debug-sources-file` reads the same data and has the identical hole.
>
> Check it against your own tree — any `.ko` with zero sources means the blind
> spot is present:
>
> ```bash
> zstdcat build/tmp/pkgdata/<machine>/debugsources/<kernel-recipe>-debugsources.json.zstd \
>   | python3 -c 'import json,sys
> d = json.load(sys.stdin)
> ko = [k for k in d if k.endswith(".ko")]
> print(len(ko), "modules,", sum(1 for k in ko if not d[k]), "with zero sources")'
> ```
>
> With the backport in `rpi5.yml`, no module reports zero sources (632 modules
> on 6.18.70). Repeat the check after a pin move: a dropped or changed backport
> brings the gap back without an error.

Provenance is Yocto's and is trusted: `testdata.IMAGE_NAME`,
`SpdxDocument.name`, and the deploy filename stem are one identity; buildhistory
records every layer revision; the deployed database `HEAD`s equal the SRCREV
pins. This guide does not add a parallel provenance system — it only makes the
host-side readers select and present one build unambiguously.

## Running a scan

```bash
make sbom-cve        # build iot-gw-image-dev with the CVE/SBOM overlay + scan
make cve-report      # summarise the CVE report (buckets, kernel split, scaffold)
make sbom-report     # summarise the SBOM (license inventory + HIGH-risk review)
make test SUITE=sbom-cve   # fixture tests for the readers (no build)
```

`make sbom-cve` is opt-in and slow (SPDX generation over the whole image); it is
deliberately not run on every build, and CI runs no Yocto builds. Reports land
in `build/tmp/deploy/images/<machine>/` and are **never committed** — they are
regenerated on demand.

## Refreshing the pin

`RELEASE.md` makes this mandatory before a release, and the reason is the one
stated above: a scan reports what was known at the pinned cutoff, not what is
known today. Shipping a count measured against a stale pin produces a
healthy-looking number that is silently blind to everything published since.

Read the current cutoff from the dated comments in `meta-iot-gateway/conf/distro/include/iotgw-cve-db.inc` — never from a
date written anywhere else. To move it:

**`DL_DIR` is a bitbake variable set in `kas/local.yml`, not a shell variable.**
An ambient `$DL_DIR` is not authoritative, and the failure is not that it is
merely unset: a leftover export can point at an old cache that no longer
receives fetches. That is worse than empty —
an empty variable yields an obviously broken path, while a stale one silently
reads a real repository whose contents stopped advancing months ago. Ask
bitbake:

```bash
# 0. Resolve DL_DIR through the same configuration the build uses.
DL_DIR=$(. scripts/env.sh >/dev/null 2>&1 && \
         kas shell kas/local.yml:kas/tpm.yml:kas/deepx.yml:kas/cve.yml \
           -c 'bitbake-getvar -q --value DL_DIR' 2>/dev/null | tail -1)
[ -d "$DL_DIR" ] || { echo "DL_DIR did not resolve: '$DL_DIR'"; exit 1; }

# 1. Ask UPSTREAM what the current head is. This is the only step that yields a
#    NEW revision — see the warning below about reading the local mirror.
git ls-remote https://github.com/CVEProject/cvelistV5.git         main
git ls-remote https://github.com/fkie-cad/nvd-json-data-feeds.git main

# 2. What is already local? Objects present here cost no network on the next
#    build. This is an informational comparison, NOT a source of new SHAs.
git -C "$DL_DIR/git2/github.com.CVEProject.cvelistV5.git"         log -1 --format='%H %ci' main
git -C "$DL_DIR/git2/github.com.fkie-cad.nvd-json-data-feeds.git" log -1 --format='%H %ci' main

# 3. Edit BOTH SRCREVs in meta-iot-gateway/conf/distro/include/iotgw-cve-db.inc to the step-1 values, updating the date
#    comment above each to that commit's date.

# 4. Confirm BOTH new values actually bind, in RECIPE context, before starting a
#    long build. Two pins were edited, so two must be verified — checking only
#    one leaves the other free to be a typo that silently keeps the old database.
. scripts/env.sh && kas shell kas/local.yml:kas/tpm.yml:kas/deepx.yml:kas/cve.yml -c "\
  bitbake-getvar -q -r sbom-cve-check-update-cvelist-native --value SRCREV; \
  bitbake-getvar -q -r sbom-cve-check-update-nvd-native     --value SRCREV"
```

> **Never take the new revision from the local mirror.** Auto-update is
> disabled and the fetch is pinned, so the mirror's `main` does not advance on
> its own — in practice it sits at exactly the commit you already pinned.
> Reading it and pasting the result back into `iotgw-cve-db.inc` is a refresh that
> changes nothing while looking like it worked. Step 1 is the only
> authoritative source.

> **Verify in recipe context, not the global datastore.**
> `bitbake-getvar --value SRCREV:pn-<recipe>` only proves the *assignment
> exists* in the configuration. `-r <recipe> --value SRCREV` resolves the
> **effective** value that recipe will fetch, after overrides and expansion —
> which is the property this step claims to check. The two agree when
> everything is correct, which is exactly why the weaker form cannot be used to
> detect the case where they don't.

Sourcing `scripts/env.sh` is not optional outside an interactive shell.
Interactive shells pick it up via direnv; **agent tool-shells and CI do not**,
and a bare `kas shell` without it re-clones the entire layer stack into the repo
root (`AGENTS.md`).

Then re-scan and **classify the whole delta**, not the top N — a refresh moves
CVEs in both directions, and the newly-visible ones are the point of the
exercise. Expect the unpatched count to rise; that is the pin's debt coming due,
not a regression.

**Cadence.** No fixed interval is mandated, but the pin's age is a release-time
question: refresh and re-scan before a release rather than shipping a count
measured against an arbitrarily old database, and state the cutoff alongside any
figure that leaves the project.

Two traps:

- The `SRCREV:pn-…` overrides are keyed on **PN** while upstream carries the
  database date in **PV**. They therefore survive a layer bump and keep binding
  whatever `iotgw-cve-db.inc` says. After a layer bump, compare them with
  upstream's recipe PV (`git -C .kas/openembedded-core ls-tree --name-only HEAD
  meta/recipes-devtools/sbom-cve-check/`): an older pin silently holds the
  database back, a newer one holds it forward.
- Local corpus clones kept for lookups are often shallow (`--depth 1`) and
  cannot serve as a fetch source for a pinned SRCREV. Check with
  `git rev-parse --is-shallow-repository` before assuming a SHA is available
  locally.

## Reading the CVE report

`make cve-report` (reader: `scripts/sbom-cve/cve-report.py`) prints:

- a provenance line naming the **dated** report file that was read;
- `# status totals: Ignored=N, Patched=N, Unpatched=N` — the scanner buckets;
- a CISA CVSS distribution and a **kernel/userland split** (the kernel needs
  config-aware triage, so it is hidden by default — `--kernel` to include);
- the sorted Unpatched rows, and, with `--cve-status`, a `CVE_STATUS[...]`
  scaffold grouped by recipe for hand triage; `--csv` dumps every row.

Useful flags: `--status <Patched|Ignored|Unpatched|*>`, `--top N`, `--all`.

`make sbom-report` gives the license inventory, category tally, download-coverage
gap (over *source* nodes only), and a HIGH-risk license review. The highest
risk expression determines the package category. Equal counts in the
license ranking are ordered alphabetically.

The CVE comparison rejects duplicate IDs within a recipe so each status
change is unambiguous. The kernel dyad check reports `no-dyad` when the
file is missing, empty or contains only comments. Keep those IDs open
for review.

## Same-build safety

Every image output shares one `IMAGE_NAME` stem, e.g.
`iot-gw-image-dev-<machine>.rootfs-<BUILDNAME>`, alongside an un-dated
`*.rootfs.*` symlink to the newest. The readers:

- resolve symlinks and select the latest **dated** report by its 14-digit
  build stamp, even if an older file was copied or touched more recently.
  Use `-i` to select a particular build or image variant;
- run a same-build check and print `# WARNING:` lines when the selected scan is
  a copy (a required `.manifest`/`.testdata.json` companion is missing), its
  testdata `IMAGE_NAME` disagrees with the stem (mismatched pairing), or a
  **newer image build exists** than the scan (image rebuilt, scan not re-run);
- accept `--strict` to exit non-zero on a cohort **integrity** failure
  (a missing/mismatched companion), and `--require-latest` to additionally fail
  when a **newer** image build exists than the scan. A stale-but-intact scan
  chosen with `-i` is a deliberate selection, so it is not an integrity failure;
  interactive use warns and continues.

**Convention:** a scan and its image outputs (`.manifest`, `.testdata.json`,
`.spdx.json`, `.sbom-cve-check.*.json`) belong together — reference and archive
them **by the shared stem**, never the symlink. `testdata.json` can contain
secrets; the readers read only its `IMAGE_NAME` and never print or copy it.

## Triaging a row into a disposition

A scanner row is not a verdict. Before adding metadata or dropping a finding
from the actionable set, ground the conclusion in a **retained, re-derivable**
artifact — record the command, not just the prose. The scanner flattens
everything to `Patched`/`Ignored`; capture the real engineering meaning:

| Disposition | Minimum evidence |
|---|---|
| `fixed-version` | shipped version (manifest) past the upstream fixed boundary/commit |
| `cpe-incorrect` | wrong-product proof (e.g. a match against a different project of the same name) |
| `not-applicable-config` | the vulnerable feature is compiled out (`do_configure`/defconfig line) **and**, if a binary, the provider is another package. **Kernel: a stronger bar applies — see below** |
| `not-applicable-platform` | the advisory's platform scope vs. this image's `aarch64` |
| `disputed` | an upstream/CNA dispute link |
| component-not-present | `files-in-image.txt` showing the package is build-closure only, not installed — express at **image/product VEX**, never a recipe `fixed` |
| left open | an explicit reason; nothing proven yet (e.g. kernel ancestry pending) |

**A wrong `Ignored` will not be corrected *for* you.** The CNA re-derivation
pass (see *Kernel CVEs*) will not reopen a row already dispositioned `Ignored`
in our report — suppression takes precedence over correction. A wrong
`fixed-version` can still be caught by a fresher database; a wrong `Ignored`
removes the row from the set that fresher data is applied to, so no amount of
better upstream data will surface it again.

That is a durability claim, not an irreversibility one: remove or correct the
originating `CVE_STATUS` and rebuild, and the row reopens normally. The point
is that nothing will *prompt* you to — the finding simply stops appearing, and
the only thing that brings it back is a human revisiting the disposition. When
the evidence is thin, leave the finding open instead.

**`not-applicable-config` for the kernel needs a stronger bar than for
userspace.** Absence from the compiled-source SPDX is *not* evidence that code
was not built — see the blind spot under *What it is*. Nor is `=m` a defence: a
module is compiled, packaged, installed in the image, and one `modprobe` or one
udev match away from being live. The bar for a kernel `not-applicable-config`
is that **no object was produced in the build tree** for the affected source.

**Our own `CVE_STATUS`: none.** Since December 2026 the layer carries no
dispositions of its own ([maintenance policy](CVE_APPLICABILITY.md#maintenance-policy));
the only entries left are in the OpenSSH recipe copied from OE-Core. Known false
matches therefore show up as open. If you add one, put it in that recipe's
`.bbappend`; build-closure-only absence belongs in image VEX or the triage
record, never in a recipe.

**Preserve uncertainty.** Do not collapse a multi-row fan-out (one CVE emitted
against many binary packages of the same source) into a single "newer version"
claim without confirming the shared source. Do not adopt OE-Core exclusions
wholesale to lower a count — each must be reviewed for applicability to this
image's configuration and threat model. `no-version-range` kernel/glibc rows
stay open until proven, not bulk-suppressed because they look old.

## Kernel CVEs

Kernel triage differs from userspace and has its own guide:
[Kernel CVE Applicability](KERNEL_CVE_APPLICABILITY.md). The question there is
**fix-commit ancestry + compiled-config reachability**, not a version-range
boundary, and answering it needs evidence this pipeline does not produce.

Three things to know before reading a kernel row here:

- The kernel recipe includes OE-Core's generic `cve-exclusion.inc` only (no
  generated version-specific list); the residual rows are what needs per-CVE
  work.
- **CNA re-derivation is adopted** — it corrects rows the pinned database
  reports from an incomplete snapshot. **Compiled-file suppression is not
  adopted**, and its output must not be used for any triage decision. They are
  two separable jobs of one tool. Procedure and rationale:
  [Kernel CVE Applicability](KERNEL_CVE_APPLICABILITY.md).
- The scanner itself closes kernel rows as `Source code not compiled by config`.
  An empty module source list makes that wrong, and a filled one does not prove
  that every source is listed. Run the blind-spot check in that guide on the
  same build, and confirm a row with the build-object oracle before relying on it.

Rows that only the re-derivation tool's filter would drop **stay visible**, carried as
`vulnerable-investigating` — open and unproven in either direction. Do not
invent a status value to express "probably not compiled";
`decode_cve_status()` warns, falls back to `Unpatched`, and discards the reason
string.

The general decision model both guides sit inside — the stage order, the
suppression and export policy, and where each kind of statement belongs — is
[CVE Applicability](CVE_APPLICABILITY.md). Patch mechanics:
[Kernel CVE Patch — Field Guide](KERNEL_CVE_PATCH.md).

## Closed components without a CVE feed

The CVE report lists every package, but a package whose only `CVE_PRODUCT` is
its own recipe name can never match an advisory. For these the report's
"0 issues" means "no feed", not "clean", and the watch is manual. Current set
(versions from an image at the current layer pins; update this table when a
pin moves):

| Component | Version on the image | Recipe | What parses untrusted input | Watch source |
|---|---|---|---|---|
| Cypress/Infineon CYW43455 Wi-Fi station firmware (`cyfmac43455-sdio-{standard,minimal}.bin`, per-board `brcmfmac43455-sdio.<board>.bin`, `.clm_blob`) | `7.45.265 (28bca26 CY) FWID 01-b677b91b`, built 2023-08-29 | `linux-firmware-rpidistro` 20240709-2~bpo12+1+rpt3 | every 802.11 management and EAPOL frame in range, before association | Raspberry Pi `firmware-nonfree` changelog (bookworm branch; newest `rpt4`, 2025-09-30, changes only CYW43439); Infineon security advisories. Upstream linux-firmware carries the older 7.45.241. |
| Bluetooth controller patch `BCM4345C0.hcd` (loaded), `BCM4345C5.hcd` | controller reports `BCM4345C0 (003.001.025) build 0000` | `bluez-firmware-rpidistro` 1.2-9+rpt3 | HCI/L2CAP/SMP from any peer in range | Raspberry Pi `bluez-firmware` repository |
| Raspberry Pi 5 bootloader EEPROM images, `recovery.bin`, `vl805-*.bin` | `pieeprom-2026-02-23` (newest shipped) | `rpi-eeprom` v2026.02.23+2712 | boot media, network boot if enabled | Raspberry Pi `rpi-eeprom` release notes |
| Raspberry Pi GPU/boot firmware on /boot (`bootcode.bin`, `fixup*.dat`, `start*.elf`) | from the pinned `rpi-bootfiles` | `rpi-bootfiles` | boot media | Raspberry Pi `firmware` repository |
| Node.js runtime (prebuilt) | 24.22.3 | `nodejs-bin` | HTTP (OTBR web UI, dev images only) | NVD (the recipe sets `CVE_PRODUCT = "nodejs:node.js"`; it has a feed, and is listed because it is a prebuilt binary) |

Rules for this table: a pin move that changes any of these recipes must update
the version column from the built artifact (`strings` on the blob, `dmesg` for
the loaded controller version), not from the recipe. A new closed component
goes here in the same change that adds it. Suppressing a finding for these
components is never possible, because there is nothing to suppress; the row is
the record that someone looked.

## Not this

- Do not commit generated SBOM/CVE artifacts (they are large and rebuildable).
- Do not synthesise `CVE_STATUS` from a version string or a CVE's age alone.
- Do not treat a matching filename timestamp as proof two artifacts share a
  build — use the stem + the readers' same-build check.
