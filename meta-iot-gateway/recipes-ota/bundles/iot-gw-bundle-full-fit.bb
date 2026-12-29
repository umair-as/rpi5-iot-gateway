SUMMARY = "RAUC bundle (rootfs + FIT bootfiles) for IoT GW images"
DESCRIPTION = "Updates rootfs and /boot for FIT-based kernel boot flow. Select image via BUNDLE_IMAGE_NAME."

require iot-gw-bundle-common.inc

# Select the image to bundle from environment (fallback to standard image)
BUNDLE_IMAGE_NAME ?= "iot-gw-image-dev"
BUNDLE_IMAGE = "${BUNDLE_IMAGE_NAME}"

BUNDLE_BASENAME = "${BUNDLE_IMAGE}-bundle-full-fit"
BUNDLE_NAME = "${BUNDLE_BASENAME}"
