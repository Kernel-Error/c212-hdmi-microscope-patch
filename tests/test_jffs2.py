import os
import stat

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
    # Clearing the accurate bit in every inode node type marks it obsolete.
    seen = {nt for nt, _o, _l in jffs2.scan(image)}
    assert jffs2.NODE_INODE in seen and jffs2.NODE_DIRENT in seen
    patched = bytearray(image)
    for nt, ofs, _ in jffs2.scan(image):
        if nt == jffs2.NODE_DIRENT:
            # hdr crc covers magic, type and length only: update it
            nt2 = nt & ~jffs2.NODE_ACCURATE
            patched[ofs + 2 : ofs + 4] = nt2.to_bytes(2, "little")
            crc = jffs2.jffs2_crc(bytes(patched[ofs : ofs + 8]))
            patched[ofs + 8 : ofs + 12] = crc.to_bytes(4, "little")
    with pytest.raises(jffs2.JFFS2Error):
        jffs2.parse_jffs2(bytes(patched))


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
