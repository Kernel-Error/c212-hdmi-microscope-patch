# c212-hdmi-microscope-patch

Small tool that turns your own SPI flash dump of a cheap HDMI microscope camera
into a patched firmware image. It can:

- set an empty (or a chosen) root password,
- stop `telnetd` from starting at boot (optional, can be kept),
- change the GUI flag and the version string used by the Qt app,
- swap the boot logo for your own JPEG (for example one with a link to a blog article: <BLOG-URL>).

Everything else (u-boot, kernel, the Qt application, all other files) stays byte-identical.

## Supported hardware and firmware

| Item | Value |
|------|-------|
| Board | C212_MAIN_V1.4 |
| SoC / sensor | HiSilicon Hi3516AV300, Sony IMX385 |
| Flash | MX25L25645G (32 MiB SPI NOR) |
| App | v1.5.0 (menu shows "V 1.5.0f") |
| Seen as | LAPSUN LS-DV1256C "IMX385 V2" and several rebrands |

`c212patch check` compares SHA256 hashes of the u-boot region, the kernel region and
`/opt/qt_app` with a built-in table and refuses anything else. Other firmware versions are
not supported on purpose.

## Legal note

This repository contains no vendor code or data: no firmware dump, no extracted files, no
vendor binaries. It only knows offsets and hashes and works on a dump that you read from
your own device.

## Requirements

- Python 3.10+ (standard library only at runtime)
- `mkfs.jffs2` (mtd-utils), `fakeroot`, `openssl` (only used for non-empty root passwords)
- No root rights needed. The tool never touches `/dev/mtd*`.

## Reading the flash

You need the original dump first, it is also your recovery image.

1. Programmer: TL866II Plus (or similar), SOIC8 clip, chip `MX25L25645G@SOIC8`.
2. Camera unpowered and unplugged (also from HDMI/USB). Clip on, read the chip **twice**.
3. Compare both reads (`cmp read1.bin read2.bin` or `sha256sum`). Only continue if they are identical.
4. Keep a copy of the original dump somewhere safe.

With minipro this is roughly `minipro -p 'MX25L25645G@SOIC8' -r read1.bin`.

## Building

```
python3 -m c212patch check dump.bin
python3 -m c212patch build dump.bin -o patched.bin --dry-run     # show what would change
python3 -m c212patch build dump.bin -o patched.bin
```

Options of `build`:

| Option | Meaning |
|--------|---------|
| `--root-password ''` | root password, default empty. Other values are hashed with `openssl passwd -6` |
| `--keep-root-password` | do not touch `/etc/shadow` |
| `--keep-telnetd` | keep the `telnetd` line in `/mm.sh` (default: removed) |
| `--gui-variant F113` | GUI flag passed to `qt_app`, one of C112 C113 C212 C213 C312 C313 C314 F106 F112 F113 L106 L112 L113 L116 (default F113 = unchanged) |
| `--app-version 150` | value of `version` in `/opt/app_conf.ini` (default unchanged) |
| `--logo FILE.jpg` | new boot logo, baseline JPEG, at most 1 MiB (original: 1920x1080) |
| `--dry-run` | apply patches in memory only, print the change list |

The output is `patched.bin` (32 MiB), `patched.bin.sha256` and `patched.bin.report.json`.

How it works: the JFFS2 rootfs (0x500000, 26 MiB) is read with a pure Python parser, the
patches are applied, and the tree is rebuilt with `mkfs.jffs2 -l -e 0x10000 -x lzo -x rtime`
inside one `fakeroot` session (ownership, FIFO). The result is padded with 0xFF.
Offsets 0 - 0x500000 (u-boot, kernel) are copied from the dump, the logo partition
(0x1F00000, 1 MiB) is either copied or replaced. Stale unix sockets in `/tmp` are dropped.

## Writing back and verifying

Write `patched.bin` with your programmer, then read it back and compare the SHA256 with
`patched.bin.sha256`. Do not skip the verify step.

## Recovery

Write the original dump back to the chip. If the camera does not boot at all this is the only
way, so keep the dump and make sure your programmer setup works before you start.

UART: header J3, 115200 8N1, 3.3 V logic (do not connect the adapter's VCC). Login as `root`;
with the default build the password is empty.

## Tests

```
python3 -m pytest
C212_DUMP=/path/to/dump.bin python3 -m pytest      # includes integration tests
```

Set `C212_REF_LIST` to a `path mode uid gid type size target` listing of the original rootfs to also validate the JFFS2 reader.
The integration tests rebuild the image and check, among other things, that `/opt/qt_app`
is byte-identical and that everything outside the patched files survives.

## Disclaimer

You flash at your own risk. A bad flash can brick the camera, and modified firmware may
void the warranty. No guarantee of any kind (see LICENSE). Not affiliated with any vendor.
