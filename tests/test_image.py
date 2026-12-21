import struct

import pytest

from c212patch import image
from c212patch import versions as v
from c212patch.cli import main


def jpeg(w=1920, h=1080, progressive=False, pad=0, end=True):
    sof = b"\xff" + (b"\xc2" if progressive else b"\xc0") + struct.pack(">HBHHB", 17, 8, h, w, 3) + b"\x01\x22\x00\x02\x11\x01\x03\x11\x01"
    return b"\xff\xd8" + sof + b"\xff\xda\x00\x02" + b"\x00" * pad + (b"\xff\xd9" if end else b"")


def test_assemble_layout():
    dump = bytes(range(256)) * (v.FLASH_SIZE // 256)
    rootfs = b"\x85\x19" * 100
    out = image.assemble(dump, rootfs, None)
    assert len(out) == v.FLASH_SIZE
    assert out[: v.ROOTFS_OFF] == dump[: v.ROOTFS_OFF]
    assert out[v.ROOTFS_OFF : v.ROOTFS_OFF + 200] == rootfs
    assert set(out[v.ROOTFS_OFF + 200 : v.LOGO_OFF]) == {0xFF}
    assert out[v.LOGO_OFF :] == dump[v.LOGO_OFF :]


def test_assemble_with_logo():
    dump = b"\x00" * v.FLASH_SIZE
    logo = jpeg(pad=1000)
    out = image.assemble(dump, b"", logo)
    assert out[v.LOGO_OFF : v.LOGO_OFF + len(logo)] == logo
    assert set(out[v.LOGO_OFF + len(logo) :]) == {0xFF}
    assert len(out) == v.FLASH_SIZE


def test_rootfs_too_big():
    with pytest.raises(image.ImageError):
        image.assemble(b"\x00" * v.FLASH_SIZE, b"\x00" * (v.ROOTFS_SIZE + 1), None)


def test_wrong_dump_size():
    with pytest.raises(image.ImageError):
        image.assemble(b"\x00" * 100, b"", None)


def test_logo_checks():
    info = image.check_logo(jpeg())
    assert (info["width"], info["height"]) == (1920, 1080) and not info["warnings"]
    with pytest.raises(image.ImageError, match="1920x1080"):
        image.check_logo(jpeg(640, 480))
    with pytest.raises(image.ImageError, match="1920x1080"):
        image.check_logo(jpeg(1080, 1920))
    with pytest.raises(image.ImageError):
        image.check_logo(jpeg(pad=v.LOGO_SIZE))
    with pytest.raises(image.ImageError):
        image.check_logo(b"GIF89a" + b"\x00" * 50)
    with pytest.raises(image.ImageError):
        image.check_logo(jpeg(progressive=True))
    with pytest.raises(image.ImageError):
        image.check_logo(jpeg(end=False))


def test_unknown_dump_refused(tmp_path, capsys):
    p = tmp_path / "x.bin"
    p.write_bytes(b"\xff" * v.FLASH_SIZE)
    assert main(["check", str(p)]) == 2
    assert "refusing unknown firmware" in capsys.readouterr().err
    assert main(["build", str(p), "-o", str(tmp_path / "o.bin")]) == 2
    assert not (tmp_path / "o.bin").exists()


def test_small_file_refused(tmp_path):
    p = tmp_path / "x.bin"
    p.write_bytes(b"abc")
    assert main(["check", str(p)]) == 2


def test_stage_aborts_on_dump_mismatch(tmp_path):
    import json

    from c212patch import rootfs

    d = tmp_path / "d.bin"
    d.write_bytes(b"abc")
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps({"dump": str(d), "dump_sha256": "0" * 64, "options": {}}))
    assert rootfs.stage_main(str(spec)) == 3
