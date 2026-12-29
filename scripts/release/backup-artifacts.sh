#!/usr/bin/env bash
# Copy flashable images and RAUC bundles out of the build directories to another
# disk, because a later BitBake run can delete them.
#
# Usage: backup-artifacts.sh [--dry-run] DEST SOURCE [SOURCE ...]
#   DEST    existing directory on the backup disk; each run makes a new folder
#           DEST/artifacts-<date>-<time>/ and never changes an older one
#   SOURCE  a repository: every deploy/images/<board> below its build/ is copied
#           (build/tmp and build/<board>/tmp), or
#           NAME=DIR: a folder that already holds saved images
#
# Copied, by name: .wic.zst and .bmap, .qcomflash, .raucb, .manifest, slot FITs and
# bootloader archives. Nothing else, so no keys and no *.testdata.json (it holds
# every build variable, passwords included). The images themselves contain
# password hashes: keep the backup disk private.
#
# A build directory that BitBake is using is skipped. Every copy is read back from
# the disk and compared. Exit: 0 complete, 1 something skipped or failed, 2 usage.
set -euo pipefail

die() { echo "ERROR: $*" >&2; exit 2; }
warn() { echo "WARNING: $*" >&2; rc=1; }

rc=0 dry=0
[ "${1:-}" = --dry-run ] && { dry=1; shift; }
[ $# -ge 2 ] || { sed -n '2,20s/^# \{0,1\}//p' "$0"; exit 2; }
dest="$1"; shift
[ -d "$dest" ] && [ -w "$dest" ] || die "$dest is not a writable directory"

run="$dest/artifacts-$(date +%Y%m%d-%H%M%S)"
work="$run.partial"
list="$(mktemp)"; trap 'rm -f "$list"' EXIT

# "<source dir> TAB <relative file> TAB <folder in the backup>" for each file.
collect() {
    local dir="$1" sub="$2" n
    n="$({ find "$dir" -maxdepth 1 -type f ! -name '*.testdata.json' \
                \( -name '*.wic.zst' -o -name '*.bmap' -o -name '*.raucb' -o -name '*.manifest' \
                   -o -name '*.qcomflash*' -o -name '*.fitImage-[abAB]' -o -name '*bootloader*.tar.gz' \) \
                -printf '%P\n'
            # A .qcomflash image is a folder: take all of it.
            find "$dir" -mindepth 2 -type f -path "$dir/*.qcomflash/*" ! -name '*.testdata.json' -printf '%P\n'
        } | sort |
        while IFS= read -r f; do printf '%s\t%s\t%s\n' "$dir" "$f" "$sub"; done | tee -a "$list" | wc -l)"
    [ "$n" -gt 0 ] || { warn "$sub: nothing to copy"; return; }
    [ -n "$(find "$dir" -maxdepth 1 \( -name '*.wic.zst' -o -name '*.qcomflash*' \) -print -quit)" ] \
        || warn "$sub: bundle only, no flashable image in $dir"
}

busy() { [ -e "$1/bitbake.lock" ] && ! flock -n -s "$1/bitbake.lock" true; }

info=""
for src in "$@"; do
    if [[ "$src" == *=* ]]; then
        [ -d "${src#*=}" ] || die "no such directory: ${src#*=}"
        collect "${src#*=}" "${src%%=*}"
        continue
    fi
    [ -d "$src/build" ] || die "$src has no build/ directory"
    name="$(basename "$(cd "$src" && pwd -P)")"
    info+="$name: commit $(git -C "$src" rev-parse HEAD), $(git -C "$src" status --porcelain | wc -l) uncommitted path(s)"$'\n'
    for d in "$src"/build/tmp/deploy/images/*/ "$src"/build/*/tmp/deploy/images/*/; do
        [ -d "$d" ] || continue
        if busy "${d%/tmp/deploy/images/*}"; then
            warn "$name/$(basename "$d"): BitBake is running there, skipped"
            continue
        fi
        collect "${d%/}" "$name/$(basename "$d")"
    done
done
[ -s "$list" ] || die "nothing to back up"

total=0
while IFS=$'\t' read -r dir f sub; do
    size="$(stat -c %s "$dir/$f")"; total=$((total + size))
    printf '%8s  %s  %s/%s\n' "$(numfmt --to=iec "$size")" "$(date -r "$dir/$f" '+%F %H:%M')" "$sub" "$f"
done < "$list"
free="$(($(stat -f -c '%a * %S' "$dest")))"
echo "Total $(numfmt --to=iec "$total"), free on the disk $(numfmt --to=iec "$free")"
[ "$free" -gt $((total + total / 20)) ] || die "not enough space"
[ "$dry" = 0 ] || exit "$rc"

mkdir "$work"
printf 'Created %s\n%s' "$(date -Iseconds)" "$info" > "$work/BUILD-INFO.txt"
while IFS=$'\t' read -r dir f sub; do
    mkdir -p "$(dirname "$work/$sub/$f")"
    # One read of the source gives both the copy and its checksum.
    sum="$(tee "$work/$sub/$f" < "$dir/$f" | sha256sum | cut -d' ' -f1)"
    touch -r "$dir/$f" "$work/$sub/$f"
    printf '%s  %s\n' "$sum" "$sub/$f" >> "$work/SHA256SUMS"
    echo "copied   $sub/$f"
done < "$list"
sync -f "$work"

# Drop the cached pages first, so that this reads the disk and not the memory.
while read -r _ f; do dd if="$work/$f" iflag=nocache count=0 status=none; done < "$work/SHA256SUMS"
(cd "$work" && sha256sum --check --quiet SHA256SUMS) || { echo "ERROR: a copy differs, see above. Kept as $work" >&2; exit 1; }
mv "$work" "$run"
sync -f "$run"
echo "Verified $(wc -l < "$run/SHA256SUMS") files in $run"
[ "$rc" = 0 ] || echo "Not complete: see the warnings above."
exit "$rc"
