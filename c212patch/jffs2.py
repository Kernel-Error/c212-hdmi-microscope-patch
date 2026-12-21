"""Pure Python JFFS2 reader (little endian images, as used on this camera)."""

from __future__ import annotations

import os
import stat
import struct
import zlib
from dataclasses import dataclass

from .tree import Entry, Tree

MAGIC = 0x1985
NODE_DIRENT = 0xE001
NODE_INODE = 0xE002
NODE_ACCURATE = 0x2000

COMPR_NONE = 0
COMPR_ZERO = 1
COMPR_RTIME = 2
COMPR_COPY = 4
COMPR_ZLIB = 6

ERASE_SIZE = 0x10000


class JFFS2Error(Exception):
    pass


def jffs2_crc(data: bytes) -> int:
    return (zlib.crc32(data, 0xFFFFFFFF) ^ 0xFFFFFFFF) & 0xFFFFFFFF


def rtime_decompress(cdata: bytes, destlen: int) -> bytes:
    positions = [0] * 256
    out = bytearray()
    pos = 0
    while len(out) < destlen:
        value = cdata[pos]
        repeat = cdata[pos + 1]
        pos += 2
        out.append(value)
        backoffs = positions[value]
        positions[value] = len(out)
        if repeat:
            if backoffs + repeat >= len(out):
                for _ in range(repeat):
                    out.append(out[backoffs])
                    backoffs += 1
            else:
                out += out[backoffs : backoffs + repeat]
    return bytes(out[:destlen])


def decompress(compr: int, cdata: bytes, dsize: int) -> bytes:
    if compr in (COMPR_NONE, COMPR_COPY):
        return cdata
    if compr == COMPR_ZERO:
        return bytes(dsize)
    if compr == COMPR_ZLIB:
        return zlib.decompress(cdata)
    if compr == COMPR_RTIME:
        return rtime_decompress(cdata, dsize)
    raise JFFS2Error(f"unsupported JFFS2 compression type {compr}")


@dataclass
class _InodeNode:
    version: int
    mode: int
    uid: int
    gid: int
    isize: int
    mtime: int
    offset: int
    dsize: int
    compr: int
    cdata: bytes


@dataclass
class _Dirent:
    version: int
    ino: int
    type: int


_HDR = struct.Struct("<HHII")
_DIRENT = struct.Struct("<IIIIBB2xII")
_INODE = struct.Struct("<IIIHHIIIIIIIBBHII")


def _decode_dev(data: bytes) -> int:
    if len(data) == 2:
        (v,) = struct.unpack("<H", data)
        return os.makedev(v >> 8, v & 0xFF)
    if len(data) == 4:
        (v,) = struct.unpack("<I", data)
        major = (v & 0xFFF00) >> 8
        minor = (v & 0xFF) | ((v >> 12) & 0xFFF00)
        return os.makedev(major, minor)
    return 0


def scan(image: bytes, erase_size: int = ERASE_SIZE):
    """Yield (nodetype, header_offset, totlen) for live nodes with a valid header CRC.

    Like the Linux driver the header CRC is computed with the ACCURATE bit forced
    on, so obsolete nodes (bit cleared) still validate and are skipped as a whole.
    """
    size = len(image)
    ofs = 0
    while ofs + 12 <= size:
        magic = image[ofs] | (image[ofs + 1] << 8)
        if magic == 0xFFFF:
            block_end = min(size, (ofs // erase_size + 1) * erase_size)
            if not image[ofs:block_end].strip(b"\xff"):
                ofs = block_end
                continue
            ofs += 4
            continue
        if magic != MAGIC:
            ofs += 4
            continue
        _m, ntype, totlen, hcrc = _HDR.unpack_from(image, ofs)
        hdr = struct.pack("<HHI", MAGIC, ntype | NODE_ACCURATE, totlen)
        if jffs2_crc(hdr) != hcrc or totlen < 12 or ofs + totlen > size:
            ofs += 4
            continue
        if ntype & NODE_ACCURATE:
            yield ntype, ofs, totlen
        ofs += (totlen + 3) & ~3


def _check_name(name: bytes) -> None:
    if not name or name in (b".", b"..") or b"/" in name or b"\0" in name:
        raise JFFS2Error(f"unsafe directory entry name {name!r}")


def parse_jffs2(image: bytes, erase_size: int = ERASE_SIZE, stats: dict | None = None) -> Tree:
    """Parse a JFFS2 image. ``stats`` (optional) receives node/CRC counters."""
    if stats is None:
        stats = {}
    for k in ("inode_ok", "dirent_ok", "inode_crc_fail", "dirent_crc_fail"):
        stats[k] = 0
    inodes: dict[int, list[_InodeNode]] = {}
    dirents: dict[tuple[int, bytes], _Dirent] = {}
    for ntype, ofs, totlen in scan(image, erase_size):
        if ntype == NODE_DIRENT:
            if totlen < 40:
                stats["dirent_crc_fail"] += 1
                continue
            pino, ver, ino, _mc, nsize, typ, ncrc, nmcrc = _DIRENT.unpack_from(image, ofs + 12)
            if (
                40 + nsize > totlen
                or jffs2_crc(image[ofs : ofs + 32]) != ncrc
                or jffs2_crc(image[ofs + 40 : ofs + 40 + nsize]) != nmcrc
            ):
                stats["dirent_crc_fail"] += 1
                continue
            stats["dirent_ok"] += 1
            name = bytes(image[ofs + 40 : ofs + 40 + nsize])
            _check_name(name)
            key = (pino, name)
            cur = dirents.get(key)
            if cur is None or ver > cur.version:
                dirents[key] = _Dirent(ver, ino, typ)
        elif ntype == NODE_INODE:
            if totlen < 68:
                stats["inode_crc_fail"] += 1
                continue
            (ino, ver, mode, uid, gid, isize, _at, mtime, _ct, offset, csize, dsize,
             compr, _ucompr, _flags, dcrc, ncrc) = _INODE.unpack_from(image, ofs + 12)
            if (
                68 + csize > totlen
                or jffs2_crc(image[ofs : ofs + 60]) != ncrc
                or jffs2_crc(image[ofs + 68 : ofs + 68 + csize]) != dcrc
            ):
                stats["inode_crc_fail"] += 1
                continue
            stats["inode_ok"] += 1
            cdata = bytes(image[ofs + 68 : ofs + 68 + csize])
            inodes.setdefault(ino, []).append(
                _InodeNode(ver, mode, uid, gid, isize, mtime, offset, dsize, compr, cdata)
            )

    children: dict[int, dict[bytes, int]] = {}
    for (pino, name), d in dirents.items():
        if d.ino == 0:
            continue
        children.setdefault(pino, {})[name] = d.ino

    def build(ino: int) -> Entry:
        nodes = sorted(inodes.get(ino, []), key=lambda n: n.version)
        if not nodes:
            raise JFFS2Error(f"inode {ino} has no data nodes")
        last = nodes[-1]
        fmt = stat.S_IFMT(last.mode)
        e = Entry("f", last.mode & 0o7777, last.uid, last.gid, last.mtime)
        if fmt == stat.S_IFDIR:
            e.kind = "d"
        elif fmt == stat.S_IFREG:
            buf = bytearray(last.isize)
            for n in nodes:
                chunk = decompress(n.compr, n.cdata, n.dsize)
                end = n.offset + len(chunk)
                if end > len(buf):
                    buf.extend(bytes(end - len(buf)))
                buf[n.offset : end] = chunk
            e.data = bytes(buf[: last.isize])
        elif fmt == stat.S_IFLNK:
            e.kind = "l"
            e.target = decompress(last.compr, last.cdata, last.dsize).decode("utf-8", "surrogateescape")
        elif fmt == stat.S_IFIFO:
            e.kind = "p"
        elif fmt == stat.S_IFSOCK:
            e.kind = "s"
        elif fmt in (stat.S_IFCHR, stat.S_IFBLK):
            e.kind = "c" if fmt == stat.S_IFCHR else "b"
            e.rdev = _decode_dev(decompress(last.compr, last.cdata, last.dsize))
        else:
            raise JFFS2Error(f"inode {ino}: unknown file type {last.mode:o}")
        return e

    tree = Tree()
    if not children.get(1) and 1 not in inodes:
        raise JFFS2Error("no root directory entries found; not a JFFS2 image?")
    if 1 in inodes:
        tree[""] = build(1)
    else:
        # Like the Linux driver: a root without inode node is a 0755 root:root dir.
        tree[""] = Entry("d", 0o755, 0, 0, 0)
    stack: list[tuple[int, str]] = [(1, "")]
    seen_dirs = {1}
    cache: dict[int, Entry] = {}
    while stack:
        ino, base = stack.pop()
        for name, cino in children.get(ino, {}).items():
            n = name.decode("utf-8", "surrogateescape")
            path = f"{base}/{n}" if base else n
            if cino not in cache:
                cache[cino] = build(cino)
            src = cache[cino]
            tree[path] = Entry(src.kind, src.mode, src.uid, src.gid, src.mtime, src.data, src.target, src.rdev)
            if src.kind == "d" and cino not in seen_dirs:
                seen_dirs.add(cino)
                stack.append((cino, path))
    return tree
