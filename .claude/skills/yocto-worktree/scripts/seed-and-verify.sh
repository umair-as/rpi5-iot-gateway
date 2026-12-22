#!/bin/bash
# Seed an agent worktree with the operator's kas/local.yml, ISOLATE its layer
# checkout, and verify the shared Yocto caches are wired, so builds restore
# from sstate instead of compiling cold (minutes vs hours).
#
# WHAT MAY BE SHARED, AND WHAT MUST NOT:
#   SHARE  DL_DIR, SSTATE_DIR      — downloads and sstate objects. Concurrent
#                                    readers/writers are safe by design.
#   SHARE  KAS_REPO_REF_DIR        — bare-repo git alternates, read-only.
#   NEVER  KAS_WORK_DIR            — the layer CHECKOUT (.kas/). Two kas
#                                    invocations sharing it will check the
#                                    layers to different pins, and the second
#                                    one rewrites the metadata underneath the
#                                    first one's running build.
#   NEVER  KAS_BUILD_DIR           — one bitbake.lock per build tree.
#
# The failure mode when KAS_WORK_DIR is shared does not look like a
# coordination problem. The running build reports "the basehash value changed
# ... metadata is not deterministic" against innocent recipes, then dies on a
# FileNotFoundError for a recipe that exists at one pin and not the other.
# Observed 2026-08-31: a worktree seeded off an older commit reverted the main
# checkout's layers mid-build and cost ~3900 tasks of cold compile.
#
# scripts/env.sh and the Makefile pin both variables to the worktree when they
# run in one. A branch older than that rule honours an inherited value instead,
# so this script also sets them explicitly.
#
# Usage (from the MAIN checkout root):
#   .claude/skills/yocto-worktree/scripts/seed-and-verify.sh <worktree-dir>
#   e.g. ... .claude/worktrees/agent-abc123
#
# Exit codes:
#   0  seeded; layer checkout isolated to this worktree, and DL_DIR /
#      SSTATE_DIR exist outside the worktree
#   1  usage / missing prerequisites (fix before building)
#   2  cache verification failed — do NOT start a build

set -u

die() { echo "ERROR: $*" >&2; exit 1; }

[ $# -eq 1 ] || die "usage: $0 <worktree-dir>"
WT=$1
[ -d "$WT" ] || die "worktree dir not found: $WT"
[ -f scripts/env.sh ] || die "scripts/env.sh not found — run this from the main checkout root"
# No local.yml means no shared-cache config exists to copy. Inventing cache
# paths here would silently produce an hours-long cold build; the operator
# owns this file (see kas/local.yml.example).
[ -f kas/local.yml ] || die "kas/local.yml missing in the main checkout — stop and ask the operator"

cp kas/local.yml "$WT/kas/local.yml" || die "failed to copy kas/local.yml into $WT/kas/"
echo "seeded: $WT/kas/local.yml"

# scripts/env.local.sh is gitignored, so `git worktree add` does NOT create it
# in the new worktree -- untracked files are not carried over. It is what sets
# KAS_REPO_REF_DIR (the bare-repo mirror used for git alternates). Without it
# kas does FULL clones of every upstream layer into the worktree instead of
# cheap alternates: several GB and a long fetch, for data already on disk.
# Not fatal, so warn rather than die, but copy it whenever the main checkout
# has one.
if [ -f scripts/env.local.sh ]; then
    cp scripts/env.local.sh "$WT/scripts/env.local.sh" \
        || die "failed to copy scripts/env.local.sh into $WT/scripts/"
    echo "seeded: $WT/scripts/env.local.sh"
else
    echo "WARNING: no scripts/env.local.sh in the main checkout — KAS_REPO_REF_DIR" >&2
    echo "         will be unset and kas will do full layer clones (slow, GBs)." >&2
fi

cd "$WT" || die "cannot cd into $WT"
[ -f scripts/env.sh ] || die "$WT has no scripts/env.sh — not a checkout of this repo?"

# Isolate the layer checkout and build dir to THIS worktree before doing
# anything that runs kas, whatever the calling shell exported.
for path in .kas build; do
    [ ! -L "$path" ] || die "$PWD/$path is a symlink; expected a worktree-local directory"
done
export KAS_WORK_DIR="$PWD/.kas"
export KAS_BUILD_DIR="$PWD/build"
mkdir -p "$KAS_WORK_DIR" || die "cannot create $KAS_WORK_DIR"

# Refuse to continue if the checkout is not actually inside this worktree.
# This is the check whose absence caused the 2026-08-31 incident.
case $KAS_WORK_DIR in
    "$PWD"/*) echo "OK: KAS_WORK_DIR=$KAS_WORK_DIR (isolated to this worktree)" ;;
    *)        die "KAS_WORK_DIR=$KAS_WORK_DIR is outside $PWD — refusing to run kas" ;;
esac

# env.sh must be sourced in the same shell as the kas call: agent shells do
# not get direnv, and bare kas would re-clone the layer stack into the CWD.
# The two exports above are already in this shell's environment, so env.sh
# leaves them alone.
vars=$(. scripts/env.sh && kas shell -c 'bitbake -e | grep -E "^(DL_DIR|SSTATE_DIR)="' kas/local.yml 2>&1 \
       | grep -E '^(DL_DIR|SSTATE_DIR)=')
[ -n "$vars" ] || { echo "ERROR: could not read DL_DIR/SSTATE_DIR via kas — inspect manually:" >&2
                    echo "  . scripts/env.sh && kas shell -c 'bitbake -e | grep -E \"^(DL_DIR|SSTATE_DIR)=\"' kas/local.yml" >&2
                    exit 2; }
echo "$vars"

# A cache dir under this worktree's own build/ means local.yml did not take
# effect (bitbake fell back to ${TOPDIR}-relative defaults) — cold build.
bad=0
ROOT=$(pwd -P)
for v in DL_DIR SSTATE_DIR; do
    val=$(printf '%s\n' "$vars" | sed -n "s/^$v=\"\(.*\)\"$/\1/p")
    case $val in
        "") echo "ERROR: $v not set"; bad=1; continue ;;
        /*) val=$(realpath -m -- "$val") ;;
        *)  echo "ERROR: $v=$val is not an absolute path"; bad=1; continue ;;
    esac
    case $val in
        "$ROOT"|"$ROOT"/*) echo "ERROR: $v=$val is inside the worktree — shared cache NOT wired"; bad=1; continue ;;
    esac
    # An unmounted cache drive leaves a path that looks right and holds nothing.
    if [ -d "$val" ]; then
        echo "OK: $v=$val"
    else
        echo "ERROR: $v=$val does not exist (cache drive not mounted?)"; bad=1
    fi
done
[ "$bad" -eq 0 ] || exit 2
# Mirror alternates are an optimisation, not a correctness requirement, so
# this reports rather than fails.
if [ -n "${KAS_REPO_REF_DIR:-}" ]; then
    echo "OK: KAS_REPO_REF_DIR=$KAS_REPO_REF_DIR (layers via git alternates)"
else
    echo "WARNING: KAS_REPO_REF_DIR unset — kas will full-clone every layer" >&2
fi

echo "shared caches wired, layer checkout isolated — safe to build"
echo "  isolated: KAS_WORK_DIR=$KAS_WORK_DIR"
echo "  isolated: KAS_BUILD_DIR=$KAS_BUILD_DIR"
echo
echo "make and scripts/env.sh select both again in every shell; a raw kas call"
echo "still needs \`. scripts/env.sh\` first."
