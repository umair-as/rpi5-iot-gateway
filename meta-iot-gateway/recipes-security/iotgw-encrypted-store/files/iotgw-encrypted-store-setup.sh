#!/usr/bin/env bash
set -Eeuo pipefail

LOG_TAG="iotgw-encstore"

log() { printf '[%s] %s\n' "$LOG_TAG" "$*" >&2; }
die() { log "ERROR: $*"; exit 1; }

on_err() { die "failed at line ${1:-?} (cmd: ${BASH_COMMAND:-sh})"; }
trap 'on_err $LINENO' ERR

# shellcheck disable=SC1091
[ -f /etc/default/iotgw-encrypted-store ] && . /etc/default/iotgw-encrypted-store

STORE_DIR="${STORE_DIR:-/data/encrypted-store}"
IMAGE_PATH="${IMAGE_PATH:-${STORE_DIR}/store.luks2.img}"
MAPPER_NAME="${MAPPER_NAME:-igwencstore}"
SIZE_MIB="${SIZE_MIB:-1024}"
RECOVERY_KEY_FILE="${RECOVERY_KEY_FILE:-${STORE_DIR}/recovery.key}"
TPM2_DEVICE="${TPM2_DEVICE:-auto}"
TPM2_PCRS="${TPM2_PCRS:-7}"
MAPPER_PATH="/dev/mapper/${MAPPER_NAME}"
LABEL_NEW="encstore-new"
LABEL_READY="encstore"

need_cmd() {
    command -v "$1" >/dev/null 2>&1 || die "missing command: $1"
}

is_mapped() {
    [ -e "$MAPPER_PATH" ]
}

is_luks() {
    cryptsetup isLuks "$IMAGE_PATH" >/dev/null 2>&1
}

is_new() {
    cryptsetup luksDump "$IMAGE_PATH" 2>/dev/null | grep -qE "^Label:[[:space:]]+${LABEL_NEW}\$"
}

has_tpm_token() {
    cryptsetup luksDump "$IMAGE_PATH" 2>/dev/null | grep -q 'systemd-tpm2'
}

ensure_recovery_key() {
    if [ -f "$RECOVERY_KEY_FILE" ]; then
        return 0
    fi
    umask 077
    head -c 48 /dev/urandom | base64 > "$RECOVERY_KEY_FILE"
    chmod 600 "$RECOVERY_KEY_FILE"
    log "created recovery key ${RECOVERY_KEY_FILE}"
}

# The image is formatted under a temporary name and renamed when complete, so
# IMAGE_PATH is either absent or a finished LUKS2 container. The label marks one
# whose filesystem was never created: the only state in which mkfs may run.
ensure_luks_image() {
    local tmp="${IMAGE_PATH}.new"

    if [ -e "$IMAGE_PATH" ]; then
        is_luks || die "${IMAGE_PATH} exists but is not a LUKS image; refusing to format it"
        return 0
    fi

    log "creating LUKS2 image ${IMAGE_PATH} (${SIZE_MIB} MiB)"
    rm -f "$tmp"
    truncate -s "${SIZE_MIB}M" "$tmp"
    cryptsetup luksFormat --type luks2 --label "$LABEL_NEW" --batch-mode \
        --key-file "$RECOVERY_KEY_FILE" "$tmp"
    sync "$tmp"
    mv "$tmp" "$IMAGE_PATH"
}

ensure_tpm_token() {
    if has_tpm_token; then
        return 0
    fi

    log "enrolling TPM token (device=${TPM2_DEVICE}, pcrs=${TPM2_PCRS})"
    systemd-cryptenroll "$IMAGE_PATH" \
        --unlock-key-file="$RECOVERY_KEY_FILE" \
        --tpm2-device="$TPM2_DEVICE" \
        --tpm2-pcrs="$TPM2_PCRS"
}

# An existing mapping is reused only when it is backed by our image.
mapping_is_ours() {
    local dev backing
    dev=$(cryptsetup status "$MAPPER_NAME" 2>/dev/null | awk '$1 == "device:" { print $2; exit }') || return 1
    [[ "$dev" =~ ^/dev/loop[0-9]+$ ]] || return 1
    backing=$(losetup --noheadings --output BACK-FILE "$dev" 2>/dev/null | sed 's/[[:space:]]*$//') || return 1
    [ -n "$backing" ] && [ "$backing" -ef "$IMAGE_PATH" ]
}

ensure_mapper() {
    if is_mapped; then
        mapping_is_ours || die "${MAPPER_PATH} is not backed by ${IMAGE_PATH}; refusing to use it"
        return 0
    fi
    cryptsetup open "$IMAGE_PATH" "$MAPPER_NAME" --key-file "$RECOVERY_KEY_FILE"
    log "opened mapper ${MAPPER_PATH}"
}

ensure_ext4() {
    local fstype rc=0
    # blkid -p exits 2 when it finds nothing; anything else is a probe error.
    fstype=$(blkid -p -o value -s TYPE "$MAPPER_PATH" 2>/dev/null) || rc=$?

    if [ "$rc" -eq 0 ] && [ "$fstype" = ext4 ]; then
        if is_new; then cryptsetup config --label "$LABEL_READY" "$IMAGE_PATH"; fi
        return 0
    fi
    [ "$rc" -eq 2 ] || die "unexpected content on ${MAPPER_PATH} (type '${fstype}', blkid exit ${rc}); refusing to format it"
    is_new || die "no filesystem found on ${MAPPER_PATH}, but the store was set up before; refusing to format it"

    mkfs.ext4 -L dataenc "$MAPPER_PATH" >/dev/null
    cryptsetup config --label "$LABEL_READY" "$IMAGE_PATH"
    log "created ext4 filesystem on ${MAPPER_PATH}"
}

main() {
    [ "$(id -u)" -eq 0 ] || die "must run as root"
    [ -d /data ] || die "/data is not available"
    [ -c /dev/tpmrm0 ] || die "/dev/tpmrm0 not found"

    need_cmd cryptsetup
    need_cmd systemd-cryptenroll
    need_cmd mkfs.ext4
    need_cmd blkid
    need_cmd base64
    need_cmd head
    need_cmd truncate
    need_cmd losetup
    need_cmd awk

    mkdir -p "$STORE_DIR"
    chmod 0700 "$STORE_DIR" || true

    ensure_recovery_key
    ensure_luks_image
    ensure_tpm_token
    ensure_mapper
    ensure_ext4

    log "setup complete for ${IMAGE_PATH} -> ${MAPPER_PATH}"
}

main "$@"
