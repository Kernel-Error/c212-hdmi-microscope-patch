"""Patches applied to the parsed rootfs tree."""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field

from .tree import Tree


class PatchError(Exception):
    pass


# flags known to qt_app v1.5.0
GUI_VARIANTS = (
    "C112", "C113", "C212", "C213", "C312", "C313", "C314",
    "F106", "F112", "F113", "L106", "L112", "L113", "L116",
)


@dataclass
class Options:
    root_password: str | None = ""  # '' = empty, None = leave unchanged
    keep_telnetd: bool = False
    gui_variant: str = "L116"
    app_version: int | None = None


def check_password(password: str) -> None:
    if any(c in password for c in "\n\r\0:"):
        raise PatchError("password must not contain newline, NUL or ':' characters")


def hash_password(password: str) -> str:
    """sha512crypt hash via ``openssl passwd -6`` (password via stdin)."""
    try:
        res = subprocess.run(
            ["openssl", "passwd", "-6", "-stdin"],
            input=password + "\n",
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise PatchError(f"openssl passwd failed: {exc}") from exc
    return res.stdout.strip()


def patch_shadow(tree: Tree, password: str) -> dict:
    check_password(password)
    path = "etc/shadow"
    if path not in tree:
        raise PatchError("/etc/shadow not found")
    text = tree.read(path).decode("utf-8")
    lines = text.split("\n")
    for i, line in enumerate(lines):
        f = line.split(":")
        if f and f[0] == "root" and len(f) >= 3:
            f[1] = hash_password(password) if password else ""
            lines[i] = ":".join(f)
            tree.write(path, "\n".join(lines).encode("utf-8"))
            return {"patch": "root-password", "mode": "set" if password else "empty"}
    raise PatchError("no root entry in /etc/shadow")


def patch_mm_sh(tree: Tree, keep_telnetd: bool, gui_variant: str) -> list[dict]:
    path = "mm.sh"
    if path not in tree:
        raise PatchError("/mm.sh not found")
    if gui_variant not in GUI_VARIANTS:
        raise PatchError(
            f"invalid GUI variant {gui_variant!r}, known: {' '.join(GUI_VARIANTS)}"
        )
    lines = tree.read(path).decode("utf-8").split("\n")
    report: list[dict] = []
    out: list[str] = []
    found_gui = False
    for line in lines:
        if not keep_telnetd and line.strip() == "telnetd":
            report.append({"patch": "telnetd-removed"})
            continue
        m = re.match(r"^(/opt/qt_app -qws )-([A-Z]\w+)(.*)$", line)
        if m:
            found_gui = True
            new = f"{m.group(1)}-{gui_variant}{m.group(3)}"
            if new != line:
                report.append({"patch": "gui-variant", "value": gui_variant})
            line = new
        out.append(line)
    if not found_gui:
        raise PatchError("qt_app start line not found in /mm.sh")
    tree.write(path, "\n".join(out).encode("utf-8"))
    return report


def patch_app_version(tree: Tree, version: int) -> dict:
    path = "opt/app_conf.ini"
    if path not in tree:
        raise PatchError("/opt/app_conf.ini not found")
    text = tree.read(path).decode("utf-8")
    new, n = re.subn(r"(?m)^(version\s*=\s*)\d+", rf"\g<1>{int(version)}", text, count=1)
    if n != 1:
        raise PatchError("version key not found in app_conf.ini")
    tree.write(path, new.encode("utf-8"))
    return {"patch": "app-version", "value": int(version)}


def apply_patches(tree: Tree, opts: Options) -> list[dict]:
    """Apply all enabled patches in place and return a list of change records."""
    report: list[dict] = []
    if opts.root_password is not None:
        report.append(patch_shadow(tree, opts.root_password))
    report += patch_mm_sh(tree, opts.keep_telnetd, opts.gui_variant)
    if opts.app_version is not None:
        report.append(patch_app_version(tree, opts.app_version))
    return report
