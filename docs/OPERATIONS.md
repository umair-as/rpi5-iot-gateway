# Operations Guide

This runbook is the practical day-to-day playbook for operating this project on:

- host build machine
- gateway target devices

Audience: operators, integrators, and maintainers.

## 1) Build And Package

| Command | Output |
|---------|--------|
| `make dev` | `iot-gw-image-dev` |
| `make prod` | `iot-gw-image-prod` |
| `make base` | `iot-gw-image-base` |
| `make desktop` | `iot-gw-image-desktop` (lab image, always with the DX-M1 stack) |
| `make bundle IMAGE=desktop` | desktop full bundle |
| `make bundle IMAGE=dev` | dev full bundle (rootfs + signed FIT boot assets) |
| `make bundle IMAGE=prod` | prod full bundle (rootfs + signed FIT boot assets) |

Initial setup:

```bash
cp kas/local.yml.example kas/local.yml
# edit kas/local.yml for local settings (keys, WiFi, feature flags)
```

Feature-gated build examples:

```bash
IOTGW_ENABLE_OTBR=1 make dev
```

Kernel feature sets (`IOTGW_KERNEL_FEATURES`) are not forwarded from the
environment; set them in `kas/local.yml` (see the commented example in
`kas/local.yml.example`).

RAUC bundles are **encrypted (`crypt`) by default**; `verity` is an explicit
opt-out. A bundle build fails rather than falling back if no usable recipient
certificate is configured, and a freshly flashed device cannot install a crypt
bundle until its decryption identity has been provisioned. Confirm what an
artifact actually is with `rauc info --no-verify <bundle>.raucb`.

For OTA feature-gate combinations (crypt default vs verity opt-out, file-key vs
TPM streaming) and the three locations device key material lives in,
see [OTA Updates](OTA_UPDATE.md), §Feature-Gating Profiles.

Release version override example:

```bash
IOTGW_VERSION_MAJOR=0 \
IOTGW_VERSION_MINOR=4 \
IOTGW_VERSION_PATCH=0 \
IOTGW_BUILD_ID=20260509 \
make bundle IMAGE=prod
```

When Makefile abstraction is not enough:

```bash
. scripts/env.sh && kas shell kas/local.yml -c 'bitbake-layers show-layers'
. scripts/env.sh && kas shell kas/local.yml -c 'bitbake-getvar -r virtual/kernel IOTGW_KERNEL_FEATURES'
```

A bare `kas` call without `scripts/env.sh` clones the layer stack into the
repo root (AGENTS.md).

## 2) Flash Media

Full write (recommended, especially for previously used cards):

```bash
zstdcat build/tmp/deploy/images/raspberrypi5/iot-gw-image-dev-raspberrypi5.rootfs.wic.zst \
  | sudo dd of=/dev/sdX bs=4M conv=fsync status=progress
```

Fast path — sparse-aware copy, then drop any stale U-Boot env file:

```bash
sudo bmaptool copy \
  build/tmp/deploy/images/raspberrypi5/iot-gw-image-dev-raspberrypi5.rootfs.wic.zst \
  /dev/sdX
sudo mount /dev/sdX2 /mnt && sudo rm -f /mnt/uboot.env && sudo umount /mnt
```

The U-Boot environment lives as a file (`uboot.env`) on the vfat `ubootenv`
partition (p2). `bmaptool` writes only mapped blocks, so a reused card can
keep its previous env file — including exhausted RAUC boot-attempt counters,
which prevents first boot. Deleting the file restores the built-in default
environment on next boot. Do **not** zero the partition itself: the vfat
filesystem and its `ubootenv` label must survive, or the `/uboot-env` mount
(`LABEL=ubootenv` in fstab) times out and boot drops to emergency mode.
Recovery from an accidentally zeroed p2: `mkfs.vfat -n ubootenv /dev/sdX2`.

The same gap affects the root slots of a card that held another image. The
unused blocks of the root filesystem are not written, but dm-verity covers them:
reading a leftover block fails verification and restarts the board. Use the full
write, or clear the old slots as below.

### Switch a card between dev and prod

Write the card; an OTA does not do it. Prod's U-Boot trusts only the YubiKey FIT
key and rejects a dev boot image. The way from dev to prod by OTA is staged and
needs a device that already trusts that key
([FIT Boot Signing](FIT_BOOT_SIGNING.md#supported-release-artifacts-under-the-release-profile)).
Everything on the card is lost, `/data` included.

1. Find the card with `lsblk -o NAME,SIZE,MODEL,TRAN` and check its size. Below it
   is `/dev/sdX`; on an `mmcblk0` reader the partitions are `mmcblk0p1` and so on.

2. Write the image with the full write above, or faster, clear the old slots first.
   This works only if the card already has the partition layout of the new image
   (same `.wks`); otherwise use the full write. `count` must cover the size of
   the new `<image>.ext4.verity` in MiB.

   ```bash
   IMG=build/tmp/deploy/images/raspberrypi5/iot-gw-image-prod-raspberrypi5.rootfs   # or -dev-
   for p in 3 4; do sudo dd if=/dev/zero of=/dev/sdX$p bs=1M count=4096 conv=fsync status=progress; done
   sudo bmaptool copy $IMG.wic.zst /dev/sdX
   sudo partprobe /dev/sdX
   sudo mount /dev/sdX2 /mnt && sudo rm -f /mnt/uboot.env && sudo umount /mnt
   ```

3. **Prod only:** replace the boot images with the YubiKey-signed pair and add the
   OTA certificates. The image as built carries file-key signed boot images, which
   prod's U-Boot rejects. The script checks the pair against the card's own device
   tree before it changes anything.

   ```bash
   sudo mount -o uid=$(id -u),gid=$(id -g) /dev/sdX1 /mnt
   scripts/release/prepare-prod-card.sh /mnt <signed-dir> <ota-cert-dir>
   sudo umount /mnt
   ```

   Dev boots as written. To give it OTA certificates, copy `ca.crt`, `device.crt`
   and `device.key` to `iotgw/ota/` on the same partition.

4. First boot: `/data` grows to the end of the card and new SSH host keys are made,
   so remove the old entry with `ssh-keygen -R <host>`. Then check
   `systemctl --failed`, `rauc status` and that the journal has entries.

5. Reboot once. On the first boot the empty `/data` has no SELinux labels yet when
   the journal and `systemd-tmpfiles` want to write there, so that boot logs to
   memory only and some `/data` directories are missing. The second boot has both
   (see [SELinux](SELINUX.md#53-labelling-the-writable-data-partition)).

## 3) Network Configuration

Network configuration is fixed at build time and changed through a new image.
`iotgw-network-units` ships the topology: `br0` bridge with `eth0` as port
(DHCP) and `wlan0` Wi-Fi driven by `wpa_supplicant@wlan0` + systemd-resolved.
Wi-Fi networks, credentials and per-SSID static addressing come from the
`IOTGW_WIFI_*` settings in `kas/local.yml` (`IOTGW_WIFI_NETWORKS`; the syntax is
documented in the recipe and in `kas/local.yml.example`). An edit under `/etc`
on the device is discarded at the next reboot.

Runtime network diagnostics:

```bash
networkctl status                 # per-link state, addresses
networkctl reload                 # re-read /etc/systemd/network
resolvectl status                 # DNS servers / resolved state
wpa_cli -i wlan0 scan && wpa_cli -i wlan0 scan_results
systemctl status systemd-networkd wpa_supplicant@wlan0
```

Wi-Fi control-plane checks:

```bash
wpa_cli -p /run/wpa_supplicant -i wlan0 ping
wpa_cli -p /run/wpa_supplicant -i wlan0 status
iw dev wlan0 link
```

Expected healthy output includes `PONG`, `wpa_state=COMPLETED`, the associated
SSID, and the assigned `wlan0` address. If `iw dev wlan0 link` shows an
association but `wpa_cli` times out, inspect the `wpa_supplicant@wlan0`
hardening drop-in:

```bash
systemctl --no-pager cat wpa_supplicant@wlan0.service
```

The `wpa_supplicant@wlan0` profile must keep `PrivateTmp=false`.
`wpa_cli` creates its reply socket under `/tmp`; a private `/tmp` lets
`wpa_supplicant` receive commands through `/run/wpa_supplicant/wlan0` but
prevents it from sending replies to the client. From an administrator shell
(`sysadm_t`, see Section 10), the namespace view can be checked with:

```bash
pid=$(pidof wpa_supplicant)
ls -l /proc/1/ns/mnt /proc/$$/ns/mnt /proc/$pid/ns/mnt
nsenter -t "$pid" -m ls -ld /tmp
```

## 4) Login Credentials (Every Image)

One policy for base, dev, desktop and prod:

| Path | Accounts | Credential |
|---|---|---|
| Serial console | `root`, `devel` | password |
| SSH | `devel` only | key only |

Neither credential works on the other path. Set both before the first build:

```bash
scripts/ssh-key-init.sh         # key pair; private half in ~/.ssh/iotgw_devel
scripts/set-image-password.sh   # root and devel hashes into kas/local.yml
```

```conf
IOTGW_DEVEL_AUTH_KEYS_FILE = "/home/me/rpi5-iot-gateway/keys/dev/ssh/devel.pub"
```

`iotgw-ssh-keys` installs that file as `/etc/ssh/authorized_keys.d/devel`, one
key per line, and the build fails without a usable key. It is the only file
sshd reads: it sits on the verified root, so an update replaces or revokes a
key, and a key in `~/.ssh` on `/data` is ignored.

SSH is key-only on every tier (`sshd_config.d/99-iotgw.conf`: password and
keyboard-interactive authentication off). Key exchange is post-quantum only
(`mlkem768x25519` or `sntrup761x25519`), so a client needs OpenSSH 8.5 or an
equivalent; "no matching key exchange method" means the client is older. RSA
user keys need 3072 bits; ECDSA, certificate and security-key logins are
refused, and compression is off. Post-quantum login keys (`ssh-keygen -t
mldsa44-ed25519`) work from an OpenSSH 10.6 client; the device also has a host
key of that type. Keep a classic key beside it: an image with an older OpenSSH,
such as the other slot, ignores the post-quantum one. The account password hashes set in
`kas/local.yml` serve the serial console, `sudo` and `newrole`; they never work
over the network.

## 5) Prod Administration And Recovery

### Posture (by design)

A prod image is administered by `devel`, over SSH with its key or on the serial
console with a password.

- `root` and `devel` have a password for the serial console, from
  `IOTGW_ROOT_PASSWORD_HASH` and `IOTGW_DEVEL_PASSWORD_HASH` in
  `kas/local.yml`. The prod build fails if either is missing or is not
  sha512crypt or yescrypt. The hashes are in the image and in every bundle, so
  anyone who has one can guess offline: use long passwords and do not
  distribute the image. The HDMI terminals have no login prompt.
- Root cannot log in over the network (`PermitRootLogin no`, `AllowUsers devel`),
  and the build refuses a prod rootfs that carries `authorized_keys` in a home
  directory.
- `devel` logs in over SSH as `staff_t`. Without `sudo` it may copy a bundle to
  `/data/ota-tmp`, run `rauc install`, `rauc status` and the mark commands, and
  read the journal. `sudo` asks for the password, except for
  `sudo systemctl reboot` and `sudo systemctl poweroff`.
- `sshd` is bound to IPv4 port 22 (`05-iotgw-listen.conf`) with password and
  keyboard-interactive authentication off and all forwarding disabled; the
  firewall admits the port from any IPv4 source.
- Diagnostic tools (`packagegroup-iot-gw-admin`) are not installed.

### What administers a prod device

| Mechanism | What it does | Depends on |
|---|---|---|
| OTA, automatic (`ota-updater.timer`) — **dev only** | Prod ships no updater (`packagegroup-iot-gw-prod` keeps periodic polling out by decision); on dev, 2 min after boot and then hourly, `ota-update-check` fetches the fleet manifest over mTLS and runs `rauc install <bundle-url>` when the manifest version is newer than the booted slot. RAUC verifies the bundle signature; the bundle hooks record the new slot as "on trial". | `/etc/ota/updater.conf` and a valid device certificate (`ota-certs-provision`: from `/boot/iotgw/ota/` on the card at first boot, then kept in `/data/ota/certs`); a reachable OTA server; a healthy `/data` (installs are refused on a degraded boot). |
| A/B fallback (U-Boot boot counters) | Each slot has `BOOT_A_LEFT`/`BOOT_B_LEFT` attempts (3 by default) in the U-Boot environment on p2. A slot on trial is marked good by `rauc-mark-good.service` on its first healthy boot (`iotgw-mark-good-gate`: a degraded boot of a slot still on trial is *not* marked good); when the attempts are exhausted U-Boot boots the other slot. Both slots exhausted: U-Boot halts. | The `/uboot-env` partition (p2) and the previous slot still holding a bootable, signed image. |
| Physical reflash | [Section 2](#2-flash-media): write the `.wic.zst` to the card. Writes every partition, including `/data`, so the device comes back provisioned from scratch (OTA certificate from the card's `/boot/iotgw/ota/` again). | Physical access. |
| `devel` over SSH | `scp bundle.raucb devel@<device>:/data/ota-tmp/`, then `ssh devel@<device> rauc install /data/ota-tmp/bundle.raucb` and `sudo systemctl reboot`; `rauc status`, `rauc status mark-good` / `mark-bad`, `journalctl` for diagnosis. The install itself runs in the RAUC daemon as on every tier. | The key (built in), network reachability, a healthy `/data`. |
| Serial console | Login as `root` (lands in `sysadm_t`) or `devel` with the password: full administration, also when the network or SSH is down. | Physical access and the password. |

### Operational limits — know these before flashing prod

- A broken automatic OTA path (expired or missing device certificate —
  `ota-updater.service` has `ConditionPathExists=/etc/ota/device.crt` — or an
  unreachable server) is recoverable by `devel` over SSH with a staged
  bundle, as long as the device is reachable and `/data` is healthy. A `/data`
  that fails to mount or fsck (degraded boot) refuses installs. SSH and the
  console still work for diagnosis, but nothing can be staged: **reflash is the
  only path** there.
- `scripts/run-target-checks.sh` cannot run on prod: it cannot enter the `sudo`
  password. Copy each check with its helper to the device and run it as root on
  the serial console, one at a time:
  `cat scripts/lib/target-check.sh scripts/ota/ota-smoke-target.sh > ota-smoke.sh`.
  `exposure` also needs `scripts/security/listen-allowlist.txt` beside it.
- Operator rollback: `rauc status mark-active <other slot>` as `devel`
  switches the next boot to the previous slot while it still holds a
  bootable, signed image; the install after that overwrites it.
- SELinux denials over SSH, as `devel`:
  `journalctl -b _TRANSPORT=audit -g 'avc:.*denied'`. journald receives every
  audit record next to `auditd` (`systemd-journald-audit.socket`), so the
  journal also holds login and command records. Prod has no analysis tools:
  save the output, analyse it on a workstation or a dev image, reproduce it
  there, and ship the fix in a bundle.
- Diagnostics: `journalctl` and `rauc status` over SSH; offline, pull the card
  and read `/data` (ext4: audit log under `/data/log/audit`, RAUC events in
  `/data/rauc-events.log`, the pre-init log is not persisted).
- A degraded boot is not visible from the outside. `edge-healthd` reports
  through the observability stack when that is enabled; otherwise the
  device simply stops taking updates.

### Dev and desktop images

The login policy is the same (Section 4). `devel` has `sudo` without a password
there, and more device groups.

### Runbook: a key for this boot, from the serial console

For a device whose built-in key is lost. Log in on the console as `root`:

```bash
sshd -T -f /etc/ssh/sshd_config_readonly 2>/dev/null | grep -iE 'allowusers|permitrootlogin|passwordauthentication|authorizedkeysfile'
cat >> /etc/ssh/authorized_keys.d/devel <<'EOF'
ssh-ed25519 AAAA... operator@workstation
EOF
```

Expected policy: `allowusers devel`, `permitrootlogin no`,
`passwordauthentication no`, `authorizedkeysfile /etc/ssh/authorized_keys.d/%u`.
The file must stay owned by root and not writable by others (`StrictModes`).
sshd reads it on every connection, so no reload is needed. The next reboot
restores the shipped file: put the new key in `IOTGW_DEVEL_AUTH_KEYS_FILE` and
ship an image.

### Cautions

- **Do not relax sshd hardening.** `PasswordAuthentication yes` or
  `PermitRootLogin yes` re-creates the surface the images are designed
  to avoid, and an edit under `/etc` is discarded at the next reboot anyway:
  `/etc` is the shipped configuration plus a tmpfs upper layer. Policy
  changes ship in the image.
- **OTA and reboot behaviour**: `/etc` and `/root` start from the slot's
  image on every boot, so nothing written there survives a reboot, a RAUC
  install or a slot switch. `/home` is bound from `/data/home` and does
  survive all three, shared by both slots.
- **The `devel` user** has its home on `/data/home/devel`. On the first boot of a
  `/data` without it, the pre-init copies the image's `/home/devel` there once;
  later images do not refresh that copy. The SSH key is not in it.

## 6) Install OTA And Verify

```bash
iotgw-rauc-install <bundle>.raucb
reboot
rauc status --detailed
journalctl -u rauc --no-pager -n 200
```

Streaming OTA:

```bash
iotgw-rauc-install https://<ota-host>:8443/bundles/<bundle>.raucb
```

## 7) Check The Boot Assembly

Every image boots through `iotgw-preinit`, which mounts `/data` and assembles
`/etc`, `/root` and `/home` before systemd. Its log and the degraded marker
are in `/run/iotgw`:

```bash
cat /run/iotgw/preinit.log
cat /run/iotgw/degraded 2>/dev/null || echo "not degraded"
findmnt -no SOURCE,FSTYPE /proc/1/root/home       # /dev/...p5[/home] ext4
cat /uboot-env/iotgw-trial-slot 2>/dev/null       # slot on trial since its install, if any
```

A degraded boot (no usable `/data`) keeps the shipped configuration (the built-in SSH
key and the console passwords still work) and refuses OTA installs. It is marked good as
usual, except on a slot still on trial since its install
(`/uboot-env/iotgw-trial-slot`), which falls back to the previous slot.

## 8) Service Health Checks

```bash
systemctl status edge-healthd
journalctl -u edge-healthd --no-pager -n 100
```

## 9) Persistent Remote Session Pattern

For repeated gateway operations, keep a tmux session on the target:

```bash
ssh -t devel@<device> 'tmux new-session -A -s gateway'
```

`-A` attaches when the session exists and creates it otherwise. The server
socket is tmux's default, `/tmp/tmux-<uid>/default`. `/tmp` is one tmpfs for
the whole system, so the session outlives SSH reconnects; it does not outlive
a reboot.

A tmux server keeps the SELinux domain of the shell that started it, and so
does every pane. A server started from a plain SSH login runs in that login's
domain (`staff_t`, see Section 10); start it from an elevated shell when the
panes are meant for administration. A client cannot attach to a server in
another domain: give the admin session its own name
(`tmux new-session -A -s gateway-admin`).

## 10) SSH Sessions, Mounts And SELinux Domains

`sshd` runs as one daemon (`sshd.service`, `sshd -D`) without a mount
namespace sandbox. An SSH shell sees the same mounts, `/etc`, `/tmp` and
`/run` as PID1 and the system services, so `findmnt /etc` or
`/proc/self/mountinfo` from SSH is the real answer and needs no `nsenter`.
What `/etc` is and what survives a reboot:
[Persistent State Architecture](PERSISTENT_STATE.md).

What differs between login paths is the SELinux domain. PAM's `pam_selinux`
picks it at login from `/etc/selinux/<policy>/contexts`:

| Login | Domain | Can administer the system |
|---|---|---|
| Serial console, `root` | `sysadm_t` | yes |
| Serial console, `devel` | `staff_t` | no: elevate with `sudo` |
| SSH, `devel` | `staff_t` | no: elevate with `sudo` |

The console mapping means physical access to the UART is administrator
access. SSH sessions start with less and elevate explicitly:

```bash
id -Z                      # current domain
sudo -i                    # members of the sudo group: lands in sysadm_r:sysadm_t
newrole -r sysadm_r        # any account whose SELinux user may hold sysadm_r; asks for the password
```

`sudo` takes the role and type from `/etc/sudoers.d/10-iotgw-admin-selinux`.
`newrole` authenticates through PAM and asks for the account's own password.

A console login as `devel` works, but its systemd user manager does not start, so
`systemctl --user` is unavailable there and `user@1000.service` leaves the system
`degraded` until the next boot
([open limitations](SELINUX_ENFORCING.md#3-open-limitations)).

Under enforcing, a `Permission denied` in an SSH shell is often the `staff_t`
domain, not a file mode or a mount. Check the domain first, then read the denial
from an administrator shell: `staff_t` cannot read the audit log, and `ausearch`
there prints `<no matches>` whatever the log holds.

```bash
id -Z                      # in the SSH shell
sudo -i                    # then, as sysadm_t:
ausearch -m avc -ts recent
```

The output of `sudo` cannot be captured in an SSH shell. `x=$(sudo cmd)` is
empty and `sudo cmd | grep -c …` prints 0, although the command ran: `sudo`
moves to `sysadm_t`, which may not write to a pipe made by `staff_t`. A 0 from
such a check means nothing. Create the pipe inside `sudo`:

```bash
sudo bash -c 'journalctl -b | grep -c "avc: *denied"'
```

Containers are rootless and belong to the `iotgw-ctr` account (its user
manager, Quadlets under `/etc/containers/systemd/users/968/`, store under its
home on `/data/home`; see `docs/CONTAINERS.md`). No container store is
administered as `sysadm_t`: there is no rootful engine, and `podman` started
from an administrator shell would use a volatile store of its own.

## 11) Persistent State

`/var` is volatile; only an explicit set of paths persists on `/data`. The full
layout — what is volatile, what persists, and what survives A/B updates — is in
[Persistent State Architecture](PERSISTENT_STATE.md), together with the
checks of the layout from PID1's view and the `ota-smoke` target check that
covers it.

## Related

- [RAUC Update Runbook](RAUC_UPDATE.md) - install semantics and troubleshooting
- [Persistent State Architecture](PERSISTENT_STATE.md) - what persists, the bind list, the pre-init
- [Security Hardening](SECURITY.md) - hardening baseline
- [Observability Stack](OBSERVABILITY.md) - stack behavior
- [FIT Boot and Signing Guide](FIT_BOOT_SIGNING.md) - FIT boot/signing path
