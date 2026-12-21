import shutil
import subprocess

import pytest

from c212patch import patches
from c212patch.patches import Options, PatchError
from c212patch.tree import Entry, Tree

SHADOW = b"root:$6$salt$hash:1:0:99999:7:::\nbin:*:1:0:99999:7:::\n"
MM = (
    b"export A='1';\n\ntelnetd\n\n/opt/camera &\n/opt/qt_app -qws -F113 &\n"
)
CONF = b"[cam]\nidentification                 = 12345\nversion                        = 150\n"


def make_tree():
    t = Tree()
    t[""] = Entry("d", 0o755)
    t["etc"] = Entry("d", 0o755)
    t["etc/shadow"] = Entry("f", 0o644, data=SHADOW)
    t["mm.sh"] = Entry("f", 0o755, data=MM)
    t["opt"] = Entry("d", 0o755)
    t["opt/app_conf.ini"] = Entry("f", 0o644, data=CONF)
    t["opt/qt_app"] = Entry("f", 0o754, data=b"\x7fELFdata")
    return t


def test_empty_root_password():
    t = make_tree()
    patches.patch_shadow(t, "")
    assert t.read("etc/shadow") == b"root::1:0:99999:7:::\nbin:*:1:0:99999:7:::\n"


@pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl missing")
def test_set_root_password():
    t = make_tree()
    patches.patch_shadow(t, "secret")
    line = t.read("etc/shadow").decode().split("\n")[0].split(":")
    assert line[1].startswith("$6$")
    salt = line[1].split("$")[2]
    again = subprocess.run(
        ["openssl", "passwd", "-6", "-salt", salt, "-stdin"],
        input="secret\n", capture_output=True, text=True, check=True,
    ).stdout.strip()
    assert again == line[1]
    assert line[2:] == ["1", "0", "99999", "7", "", "", ""]


def test_shadow_without_root():
    t = make_tree()
    t.write("etc/shadow", b"bin:*:1:0:::::\n")
    with pytest.raises(PatchError):
        patches.patch_shadow(t, "")


def test_telnetd_removed_and_kept():
    t = make_tree()
    rep = patches.patch_mm_sh(t, False, "F113")
    assert b"telnetd" not in t.read("mm.sh")
    assert rep == [{"patch": "telnetd-removed"}]
    assert t.read("mm.sh").endswith(b"/opt/qt_app -qws -F113 &\n")
    t = make_tree()
    assert patches.patch_mm_sh(t, True, "F113") == []
    assert t.read("mm.sh") == MM


def test_gui_variant():
    t = make_tree()
    patches.patch_mm_sh(t, True, "C212")
    assert b"/opt/qt_app -qws -C212 &" in t.read("mm.sh")
    # a second run must still find the (already changed) start line
    patches.patch_mm_sh(t, True, "L112")
    assert b"/opt/qt_app -qws -L112 &" in t.read("mm.sh")
    for bad in ("113", "F1 &; reboot", "F", "X212", "F1134", "F114", "C111", "L117", "f113"):
        with pytest.raises(PatchError):
            patches.patch_mm_sh(make_tree(), True, bad)


def test_app_version():
    t = make_tree()
    patches.patch_app_version(t, 151)
    assert b"= 151\n" in t.read("opt/app_conf.ini")
    assert b"identification                 = 12345" in t.read("opt/app_conf.ini")


def test_apply_patches_leaves_qt_app_alone():
    t = make_tree()
    patches.apply_patches(t, Options(app_version=151))
    assert t.read("opt/qt_app") == b"\x7fELFdata"


def test_keep_root_password_option():
    t = make_tree()
    patches.apply_patches(t, Options(root_password=None))
    assert t.read("etc/shadow") == SHADOW


def test_gui_variant_allowlist_complete():
    assert len(patches.GUI_VARIANTS) == 14 and "F113" in patches.GUI_VARIANTS
    for var in patches.GUI_VARIANTS:
        t = make_tree()
        patches.patch_mm_sh(t, True, var)
        assert f"-qws -{var} &".encode() in t.read("mm.sh")


def test_password_with_newline_or_colon_rejected():
    for bad in ("a\nb", "a\rb", "a:b", "a\0b"):
        with pytest.raises(PatchError):
            patches.patch_shadow(make_tree(), bad)


def test_default_gui_variant_is_l116():
    assert patches.Options().gui_variant == "L116"
    t = make_tree()
    patches.patch_mm_sh(t, False, patches.Options().gui_variant)
    assert t.read("mm.sh").endswith(b"/opt/qt_app -qws -L116 &\n")
