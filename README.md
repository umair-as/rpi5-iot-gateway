<div align="center">

#  IoT Gateway OS for Raspberry Pi 5

**A Yocto-based Linux distribution for IoT gateway applications**

[![release-hygiene](https://github.com/umair-as/rpi5-iot-gateway/actions/workflows/release-hygiene.yml/badge.svg?branch=main)](https://github.com/umair-as/rpi5-iot-gateway/actions/workflows/release-hygiene.yml)
[![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Yocto](https://img.shields.io/badge/Yocto-wrynose-orange.svg)](https://www.yoctoproject.org/)
[![Platform](https://img.shields.io/badge/platform-Raspberry%20Pi%205-c51a4a.svg)](https://www.raspberrypi.com/products/raspberry-pi-5/)
[![RAUC](https://img.shields.io/badge/OTA-RAUC-green.svg)](https://rauc.io/)
[![SELinux](https://img.shields.io/badge/SELinux-enforcing-2e7d32.svg)](docs/SELINUX.md)

</div>

---

## 📋 Overview

A hardened embedded Linux distribution for IoT gateways on the Raspberry Pi 5,
built with the Yocto Project and KAS.

- 🛡️ **SELinux enforcing** on every image, with a policy module for the gateway services
- 🔐 **Verified boot**: signed FIT images and a dm-verity root filesystem
- 🔄 **A/B updates** with RAUC: signed and encrypted bundles, rollback to the previous slot
- 📦 **Rootless Podman containers** in every image, managed by systemd
- 🔑 **TPM 2.0** support for device keys
- ⚡ **AI acceleration** with the DEEPX DX-M1 PCIe NPU on the base, dev and desktop images
- 🔒 **Hardened** kernel, compiler flags and services, with SBOM and CVE reports
- 🌐 **OpenThread Border Router** as an option

---

## 📦 Image Variants

| Image | Purpose | Build |
|-------|---------|-------|
| `iot-gw-image-base` | Minimal system | `make base` |
| `iot-gw-image-dev` | Development and debugging tools | `make dev` |
| `iot-gw-image-prod` | Lean and locked down | `make prod` |
| `iot-gw-image-desktop` | Lab demo with Weston, not hardened | `make desktop` |

Images with the DX-M1 stack contain proprietary vendor software and must not be
redistributed ([licensing](docs/DEEPX_DXM1.md#9-licensing)).

---

## 🚀 Quick Start

1. **Configure.** Install [KAS](https://kas.readthedocs.io), then copy the
   example configuration and set your signing keys and login credentials in it:

   ```bash
   cp kas/local.yml.example kas/local.yml
   ```

   Guides: [FIT signing keys](docs/FIT_BOOT_SIGNING.md),
   [RAUC keys](docs/RAUC_PKI.md),
   [login credentials](docs/OPERATIONS.md#4-login-credentials-every-image).

2. **Build** an image. `make help` lists all targets.

   ```bash
   make dev
   ```

3. **Flash and boot**: [Flash Media](docs/OPERATIONS.md#2-flash-media).

To update a running device, see the [RAUC Update Runbook](docs/RAUC_UPDATE.md).

---

## 📚 Documentation

**Build and operate**
- [Operations](docs/OPERATIONS.md): build, flash, network, logins, recovery
- [Partition Layouts](docs/PARTITIONS.md): A/B partitions and sizing
- [Persistent State](docs/PERSISTENT_STATE.md): what survives a reboot and an update
- [Kernel Configuration](docs/KERNEL.md): feature sets and fragments
- [Release Process](docs/RELEASE.md): tagging, release build, evidence

**Updates and signing**
- [RAUC Update Runbook](docs/RAUC_UPDATE.md): install, check slots, troubleshoot
- [OTA Updates](docs/OTA_UPDATE.md): update server, device certificates, encryption
- [RAUC PKI](docs/RAUC_PKI.md): keys and certificates for bundles
- [FIT Boot and Signing](docs/FIT_BOOT_SIGNING.md): signed boot, HSM and YubiKey

**Security**
- [Security Hardening](docs/SECURITY.md): kernel, compiler, services, audit
- [Threat Model](docs/THREAT_MODEL.md): threats and controls
- [SELinux](docs/SELINUX.md): concepts and local policy
- [SELinux Enforcing](docs/SELINUX_ENFORCING.md): diagnosing denials, known gaps
- [U-Boot Hardening](docs/UBOOT_HARDENING.md): bootloader lockdown
- [TPM Requirements](docs/TPM_REQUIREMENTS.md): TPM use and measured boot design

**Vulnerability management**
- [SBOM and CVE Scanning](docs/SBOM_CVE.md): produce and read the reports
- [CVE Applicability](docs/CVE_APPLICABILITY.md): decide whether a CVE applies
- [Kernel CVE Applicability](docs/KERNEL_CVE_APPLICABILITY.md), [Kernel CVE Patches](docs/KERNEL_CVE_PATCH.md), [Driver Backports](docs/KERNEL_DRIVER_BACKPORT.md)

**Features**
- [Containers](docs/CONTAINERS.md): rootless Podman and adding a workload
- [DEEPX DX-M1](docs/DEEPX_DXM1.md): build, firmware, acceptance
- [AI Acceleration 101](docs/AI_ACCELERATION_101.md) and [Architecture](docs/AI_ACCELERATION_ARCHITECTURE.md)
- [OpenThread Border Router](docs/OTBR.md): setup and commissioning

---

## 📄 License

**MIT License**: see [LICENSE](LICENSE) for details.

Individual components retain their respective licenses.
