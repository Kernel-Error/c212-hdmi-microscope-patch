"""Known firmware dumps. Only hashes and offsets, no vendor content."""

from __future__ import annotations

FLASH_SIZE = 32 * 1024 * 1024

# Flash layout (kernel mtdparts)
UBOOT_OFF = 0x000000
KERNEL_OFF = 0x100000
ROOTFS_OFF = 0x500000
ROOTFS_SIZE = 26 * 1024 * 1024  # 0x1A00000
LOGO_OFF = 0x1F00000
LOGO_SIZE = 0x100000

SUPPORTED = [
    {
        "name": "C212_MAIN_V1.4 / app v1.5.0 (Hi3516AV300, IMX385)",
        "board": "C212",
        "app_version": "1.5.0",
        "size": FLASH_SIZE,
        "uboot_sha256": "db750c39bfe0baabc0985327d6408b06d6c964ee7bcfe713da81cd4db506fc75",
        "kernel_sha256": "8081fccdabd1674a63fcb2feb0e7d940e33cea7f77235a40c9afb218ba12c4a4",
        "qt_app_sha256": "b6baf37cf5ed45471366976fb29f84d710b8ede6d3d340d08c6c24ae348c1367",
        # informational, not required to match (rootfs may differ after settings changes)
        "full_sha256": "c329a0c823e0ba0193e2a8ddde2dbfddea0cfdffb7a4743f6e87c312522c5720",
    }
]
