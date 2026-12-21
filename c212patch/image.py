"""Flash image identification, logo validation and assembly."""

from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass

from . import versions as v
from .jffs2 import parse_jffs2
from .tree import Tree


class ImageError(Exception):
    pass


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def region(dump: bytes, off: int, size: int) -> bytes:
    return dump[off : off + size]


def rootfs_tree(dump: bytes) -> Tree:
    return parse_jffs2(region(dump, v.ROOTFS_OFF, v.ROOTFS_SIZE))


@dataclass
class Identification:
    size: int
    uboot_sha256: str
    kernel_sha256: str
    qt_app_sha256: str | None
    match: dict | None
    problems: list[str]


def identify(dump: bytes, tree: Tree | None = None) -> Identification:
    problems: list[str] = []
    if len(dump) != v.FLASH_SIZE:
        problems.append(f"size is {len(dump)} bytes, expected {v.FLASH_SIZE}")
    uboot = sha256(region(dump, v.UBOOT_OFF, v.KERNEL_OFF - v.UBOOT_OFF))
    kernel = sha256(region(dump, v.KERNEL_OFF, v.ROOTFS_OFF - v.KERNEL_OFF))
    qt = None
    if len(dump) >= v.ROOTFS_OFF + 0x1000:
        try:
            tree = tree or rootfs_tree(dump)
            if "opt/qt_app" in tree:
                qt = sha256(tree.read("opt/qt_app"))
            else:
                problems.append("/opt/qt_app not found in rootfs")
        except Exception as exc:  # noqa: BLE001 - report any parser failure
            problems.append(f"rootfs could not be parsed: {exc}")
    match = None
    for entry in v.SUPPORTED:
        if (
            len(dump) == entry["size"]
            and uboot == entry["uboot_sha256"]
            and kernel == entry["kernel_sha256"]
            and qt == entry["qt_app_sha256"]
        ):
            match = entry
    if match is None:
        problems.append("dump does not match any supported firmware version")
    return Identification(len(dump), uboot, kernel, qt, match, problems)


def check_logo(data: bytes) -> dict:
    """Validate a boot logo JPEG. Returns info dict, raises ImageError."""
    if len(data) > v.LOGO_SIZE:
        raise ImageError(f"logo is {len(data)} bytes, limit is {v.LOGO_SIZE}")
    if data[:3] != b"\xff\xd8\xff":
        raise ImageError("logo is not a JPEG file")
    if not data.rstrip(b"\x00").endswith(b"\xff\xd9"):
        raise ImageError("logo JPEG is truncated (no end-of-image marker)")
    info = {"bytes": len(data), "width": None, "height": None, "progressive": False, "warnings": []}
    o = 2
    while o + 4 <= len(data):
        if data[o] != 0xFF:
            o += 1
            continue
        marker = data[o + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7 or marker == 0xFF:
            o += 1 if marker == 0xFF else 2
            continue
        (ln,) = struct.unpack_from(">H", data, o + 2)
        if marker in (0xC0, 0xC1, 0xC2):
            h, w = struct.unpack_from(">HH", data, o + 5)
            info.update(width=w, height=h, progressive=(marker == 0xC2))
            break
        if marker == 0xDA:
            break
        o += 2 + ln
    if info["width"] is None:
        raise ImageError("could not find JPEG frame header")
    if info["progressive"]:
        raise ImageError("progressive JPEG is not supported by the boot loader; save as baseline")
    if (info["width"], info["height"]) != (1920, 1080):
        raise ImageError(
            f"logo is {info['width']}x{info['height']}, the boot loader needs exactly 1920x1080"
        )
    return info


def assemble(dump: bytes, rootfs_jffs2: bytes, logo: bytes | None) -> bytes:
    if len(dump) != v.FLASH_SIZE:
        raise ImageError("dump has the wrong size")
    if len(rootfs_jffs2) > v.ROOTFS_SIZE:
        raise ImageError(
            f"new rootfs is {len(rootfs_jffs2)} bytes, partition holds {v.ROOTFS_SIZE}"
        )
    rootfs = rootfs_jffs2 + b"\xff" * (v.ROOTFS_SIZE - len(rootfs_jffs2))
    if logo is None:
        logo_part = dump[v.LOGO_OFF : v.LOGO_OFF + v.LOGO_SIZE]
    else:
        check_logo(logo)
        logo_part = logo + b"\xff" * (v.LOGO_SIZE - len(logo))
    out = dump[: v.ROOTFS_OFF] + rootfs + logo_part
    assert len(out) == v.FLASH_SIZE
    return out
