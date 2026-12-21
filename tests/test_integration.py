"""Integration tests, need C212_DUMP=/path/to/own/dump (and fakeroot, mkfs.jffs2)."""

import hashlib
import json
import os
from pathlib import Path

import pytest

from c212patch import image
from c212patch import versions as v
from c212patch.cli import main

from conftest import requires_jffs2_tools
from test_image import jpeg

REF = Path(os.environ.get("C212_REF_LIST", "reference-list-not-set"))


def test_check(dump_path, capsys):
    assert main(["check", dump_path]) == 0
    out = capsys.readouterr().out
    assert "supported" in out and "b6baf37c" in out


def test_identify(dump_bytes, dump_tree):
    ident = image.identify(dump_bytes, dump_tree)
    assert ident.match and not [p for p in ident.problems]


@pytest.mark.skipif(not REF.is_file(), reason="reference list missing")
def test_reader_matches_reference(dump_tree):
    ref = {}
    for line in REF.read_text().splitlines():
        p = line.split(" ", 6)
        ref["" if p[0] == "." else p[0][2:]] = p
    for path, e in dump_tree.entries.items():
        if e.kind == "s":
            continue
        r = ref[path]
        assert r[4] == e.kind, path
        assert int(r[1], 8) == e.mode, path
        assert (int(r[2]), int(r[3])) == (e.uid, e.gid), path
        if e.kind == "f" and path != "etc/shadow":
            assert int(r[5]) == len(e.data), path
        if e.kind == "l":
            assert r[6] == e.target, path
    assert set(ref) - {"etc/shadow"} <= set(dump_tree.entries)


@requires_jffs2_tools
def test_full_build(dump_path, dump_bytes, dump_tree, tmp_path):
    logo = jpeg(pad=5000)
    lp = tmp_path / "logo.jpg"
    lp.write_bytes(logo)
    out = tmp_path / "img.bin"
    rc = main(["build", dump_path, "-o", str(out), "--logo", str(lp), "--app-version", "151"])
    assert rc == 0
    data = out.read_bytes()
    assert len(data) == v.FLASH_SIZE
    assert data[: v.ROOTFS_OFF] == dump_bytes[: v.ROOTFS_OFF]
    assert data[v.LOGO_OFF : v.LOGO_OFF + len(logo)] == logo
    digest = hashlib.sha256(data).hexdigest()
    assert (tmp_path / "img.bin.sha256").read_text().split()[0] == digest
    report = json.loads((tmp_path / "img.bin.report.json").read_text())
    assert report["output_sha256"] == digest and report["rootfs_free_bytes"] > 0

    new = image.rootfs_tree(data)
    assert new.read("etc/shadow").startswith(b"root::1:0:99999:7:::")
    assert b"telnetd" not in new.read("mm.sh")
    assert b"= 151" in new.read("opt/app_conf.ini")
    # untouched files, metadata and special files survive the rebuild
    changed = {"etc/shadow", "mm.sh", "opt/app_conf.ini"}
    for path, e in dump_tree.entries.items():
        if e.kind == "s":
            assert path not in new.entries
            continue
        n = new[path]
        assert (n.kind, n.mode, n.uid, n.gid, n.target) == (e.kind, e.mode, e.uid, e.gid, e.target), path
        if path not in changed:
            assert n.data == e.data, path
    assert new["opt/hifb_fifo"].kind == "p"
    # the Qt application must be byte-identical
    assert new.read("opt/qt_app") == dump_tree.read("opt/qt_app")


def test_dry_run(dump_path, capsys):
    assert main(["build", dump_path, "--dry-run"]) == 0
    rep = json.loads(capsys.readouterr().out)
    assert rep["dry_run"] and {"patch": "telnetd-removed"} in rep["changes"]


def test_real_dump_has_no_crc_failures(dump_bytes):
    from c212patch.jffs2 import parse_jffs2

    st = {}
    parse_jffs2(dump_bytes[v.ROOTFS_OFF : v.ROOTFS_OFF + v.ROOTFS_SIZE], stats=st)
    assert st["inode_ok"] > 1000 and st["dirent_ok"] > 100
    assert st["inode_crc_fail"] == 0 and st["dirent_crc_fail"] == 0
