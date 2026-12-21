import os
import stat
import struct

import pytest

from c212patch import jffs2
from c212patch.tree import Tree, write_tree

from conftest import requires_jffs2_tools


@requires_jffs2_tools
def test_reads_small_image(small_jffs2):
    image, src = small_jffs2
    tree = jffs2.parse_jffs2(image)
    assert tree[""].kind == "d"
    assert tree["etc/hello.txt"].data == b"hello world\n"
    assert tree["etc/hello.txt"].mode == 0o640
    assert tree["etc/hello.txt"].uid == 6007 and tree["etc/hello.txt"].gid == 6007
    assert tree["etc/link"].kind == "l" and tree["etc/link"].target == "hello.txt"
    assert tree["dir/sub/link2"].target == "../etc/hello.txt"
    assert tree["opt/fifo"].kind == "p"
    assert tree["opt"].kind == "d" and tree["opt"].uid == 6007
    assert tree["opt/random.bin"].mode == 0o4755 and tree["opt/random.bin"].uid == 0
    assert tree["opt/compressible.bin"].data == b"abcabcabc" * 5000
    assert tree["opt/random.bin"].data == (src / "opt/random.bin").read_bytes()
    assert tree["opt/pattern.bin"].data == (src / "opt/pattern.bin").read_bytes()


@requires_jffs2_tools
def test_obsolete_nodes_ignored(small_jffs2):
    image, _ = small_jffs2
    seen = {nt for nt, _o, _l in jffs2.scan(image)}
    assert jffs2.NODE_INODE in seen and jffs2.NODE_DIRENT in seen
    patched = bytearray(image)
    for nt, ofs, _ in jffs2.scan(image):
        if nt == jffs2.NODE_DIRENT:
            # clear the accurate bit but keep the header CRC (kernel computes it with the bit on)
            patched[ofs + 2 : ofs + 4] = (nt & ~jffs2.NODE_ACCURATE).to_bytes(2, "little")
    assert not any(nt == jffs2.NODE_DIRENT for nt, _o, _l in jffs2.scan(bytes(patched)))
    with pytest.raises(jffs2.JFFS2Error):
        jffs2.parse_jffs2(bytes(patched))


@requires_jffs2_tools
def test_small_image_has_no_crc_failures(small_jffs2):
    image, _ = small_jffs2
    st = {}
    jffs2.parse_jffs2(image, stats=st)
    assert st["inode_ok"] > 0 and st["dirent_ok"] > 0
    assert st["inode_crc_fail"] == 0 and st["dirent_crc_fail"] == 0


def _node(ntype, body, accurate=True):
    totlen = 12 + len(body)
    hdr = struct.pack("<HHI", jffs2.MAGIC, ntype | jffs2.NODE_ACCURATE, totlen)
    hcrc = jffs2.jffs2_crc(hdr)
    if not accurate:
        hdr = struct.pack("<HHI", jffs2.MAGIC, ntype & ~jffs2.NODE_ACCURATE, totlen)
    raw = hdr + struct.pack("<I", hcrc) + body
    return raw + b"\xff" * (-len(raw) % 4)


def _inode(ino, ver, mode, data, bad_data_crc=False, accurate=True):
    fixed = struct.pack("<IIIHHIIIIIIIBBH", ino, ver, mode, 0, 0, len(data), 0, 0, 0, 0,
                        len(data), len(data), jffs2.COMPR_NONE, 0, 0)
    hdr = struct.pack("<HHI", jffs2.MAGIC, jffs2.NODE_INODE | 0x2000, 12 + 56 + len(data))
    ncrc = jffs2.jffs2_crc(hdr + struct.pack("<I", jffs2.jffs2_crc(hdr)) + fixed)
    dcrc = jffs2.jffs2_crc(data) ^ (1 if bad_data_crc else 0)
    return _node(jffs2.NODE_INODE, fixed + struct.pack("<II", dcrc, ncrc) + data, accurate)


def _dirent(pino, ver, ino, name, typ=8):
    fixed = struct.pack("<IIIIBB2x", pino, ver, ino, 0, len(name), typ)
    totlen = 12 + 28 + len(name)
    hdr = struct.pack("<HHI", jffs2.MAGIC, jffs2.NODE_DIRENT | 0x2000, totlen)
    ncrc = jffs2.jffs2_crc(hdr + struct.pack("<I", jffs2.jffs2_crc(hdr)) + fixed)
    return _node(jffs2.NODE_DIRENT, fixed + struct.pack("<II", ncrc, jffs2.jffs2_crc(name)) + name)


def _img(*nodes, size=0x10000):
    raw = b"".join(nodes)
    return raw + b"\xff" * (size - len(raw))


DIR = 0o040755
REG = 0o100644


def test_synthetic_baseline():
    img = _img(_inode(1, 1, DIR, b""), _dirent(1, 1, 2, b"f"), _inode(2, 1, REG, b"old"))
    st = {}
    t = jffs2.parse_jffs2(img, stats=st)
    assert t["f"].data == b"old"
    assert st["inode_crc_fail"] == 0 and st["dirent_crc_fail"] == 0


def test_bad_data_crc_falls_back_to_older_version():
    img = _img(_inode(1, 1, DIR, b""), _dirent(1, 1, 2, b"f"), _inode(2, 1, REG, b"old"),
               _inode(2, 2, REG, b"new", bad_data_crc=True))
    st = {}
    t = jffs2.parse_jffs2(img, stats=st)
    assert t["f"].data == b"old"
    assert st["inode_crc_fail"] == 1


def test_valid_newer_version_wins():
    img = _img(_inode(1, 1, DIR, b""), _dirent(1, 1, 2, b"f"), _inode(2, 1, REG, b"old"),
               _inode(2, 2, REG, b"new"))
    assert jffs2.parse_jffs2(img)["f"].data == b"new"


def test_obsolete_node_skipped_by_totlen():
    # An obsolete node whose payload looks like a valid newer node must not be scanned into.
    inner = _inode(2, 9, REG, b"evil")
    obsolete = _node(jffs2.NODE_INODE, b"\x00" * 8 + inner + b"\x00" * 4, accurate=False)
    img = _img(_inode(1, 1, DIR, b""), _dirent(1, 1, 2, b"f"), _inode(2, 1, REG, b"old"), obsolete)
    assert jffs2.parse_jffs2(img)["f"].data == b"old"
    assert len(list(jffs2.scan(img))) == 3


@pytest.mark.parametrize("name", [b"", b".", b"..", b"a/b", b"a\0b"])
def test_unsafe_names_rejected(name):
    img = _img(_inode(1, 1, DIR, b""), _dirent(1, 1, 2, name), _inode(2, 1, REG, b"x"))
    with pytest.raises(jffs2.JFFS2Error, match="unsafe"):
        jffs2.parse_jffs2(img)


def test_rtime_roundtrip_known_vector():
    # value, repeat pairs: 'a' (no repeat), 'a' with repeat 3 copies back-reference
    assert jffs2.rtime_decompress(bytes([0x61, 0, 0x61, 3]), 5) == b"aaaaa"
    assert jffs2.rtime_decompress(bytes([0x61, 0, 0x62, 0, 0x61, 1]), 4) == b"abab"[:3] + b"b"


def test_unsupported_compression():
    with pytest.raises(jffs2.JFFS2Error):
        jffs2.decompress(7, b"", 0)


def test_garbage_is_not_jffs2():
    with pytest.raises(jffs2.JFFS2Error):
        jffs2.parse_jffs2(b"\xff" * 0x20000)


def test_write_tree_roundtrip(tmp_path):
    t = Tree()
    from c212patch.tree import Entry

    t[""] = Entry("d", 0o755)
    t["a"] = Entry("d", 0o700)
    t["a/f"] = Entry("f", 0o640, data=b"x", mtime=1000)
    t["a/l"] = Entry("l", 0o777, target="f")
    t["p"] = Entry("p", 0o644)
    t["sock"] = Entry("s", 0o644)
    r = tmp_path / "r"
    r.mkdir()
    write_tree(t, r)
    assert (r / "a/f").read_bytes() == b"x"
    assert stat.S_IMODE(os.stat(r / "a/f").st_mode) == 0o640
    assert stat.S_IMODE(os.stat(r / "a").st_mode) == 0o700
    assert os.readlink(r / "a/l") == "f"
    assert stat.S_ISFIFO(os.stat(r / "p").st_mode)
    assert not (r / "sock").exists()
    assert int(os.stat(r / "a/f").st_mtime) == 1000
