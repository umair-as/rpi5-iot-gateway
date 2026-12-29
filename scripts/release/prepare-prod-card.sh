#!/usr/bin/env bash
# Finish a freshly written prod card: replace the file-key signed boot images on
# its boot partition with the YubiKey-signed pair, and add the OTA certificates.
# Without this U-Boot rejects both slots (docs/OPERATIONS.md, "Switch a card
# between dev and prod").
#
# Usage: prepare-prod-card.sh BOOT_MOUNT SIGNED_DIR OTA_CERT_DIR
#   BOOT_MOUNT    where the card's boot partition (p1) is mounted, writable
#   SIGNED_DIR    holds <image>.fitImage-a and -b after signing
#   OTA_CERT_DIR  holds ca.crt, device-filekey.crt and device-filekey.key
# Environment: IMAGE (default iot-gw-image-prod-raspberrypi5.rootfs)
set -euo pipefail

[ $# -eq 3 ] || { sed -n '2,12s/^# \{0,1\}//p' "$0"; exit 2; }
boot="$1" signed="$2" certs="$3"
image="${IMAGE:-iot-gw-image-prod-raspberrypi5.rootfs}"
dtb="$boot/bcm2712-rpi-5-b.dtb"

die() { echo "STOP: $*" >&2; exit 1; }

command -v fit_check_sign >/dev/null || die "fit_check_sign not found (U-Boot tools). Nothing changed."
for f in "$dtb" "$boot/fitImage-a" "$boot/fitImage-b"; do
    [ -f "$f" ] || die "$boot is not a gateway boot partition: $f is missing. Nothing changed."
done
for f in ca.crt device-filekey.crt device-filekey.key; do
    [ -s "$certs/$f" ] || die "$certs/$f is missing. Nothing changed."
done
# Checked against the trust anchor on this very card, before any change.
for s in a b; do
    fit_check_sign -f "$signed/$image.fitImage-$s" -k "$dtb" >/dev/null 2>&1 \
        || die "the signed fitImage-$s does not verify against this card's DTB. Nothing changed."
done

for s in a b; do cp "$signed/$image.fitImage-$s" "$boot/fitImage-$s"; done
mkdir -p "$boot/iotgw/ota"
cp "$certs/ca.crt" "$boot/iotgw/ota/ca.crt"
cp "$certs/device-filekey.crt" "$boot/iotgw/ota/device.crt"
cp "$certs/device-filekey.key" "$boot/iotgw/ota/device.key"
sync
for s in a b; do
    cmp "$signed/$image.fitImage-$s" "$boot/fitImage-$s"
    fit_check_sign -f "$boot/fitImage-$s" -k "$dtb" >/dev/null 2>&1 || die "fitImage-$s on the card does not verify"
    echo "OK  fitImage-$s on the card verifies"
done
echo "Card is ready. Unmount it before you pull it out."
