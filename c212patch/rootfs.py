"""Build a patched JFFS2 rootfs from a dump (runs mkfs.jffs2 inside fakeroot)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

from . import versions as v
from .image import rootfs_tree
from .patches import Options, PatchError, apply_patches
from .tree import Tree, write_tree

MKFS_ARGS = ["-l", "-e", "0x10000", "-x", "lzo", "-x", "rtime"]


def patched_tree(dump: bytes, opts: Options) -> tuple[Tree, list[dict]]:
    tree = rootfs_tree(dump)
    return tree, apply_patches(tree, opts)


def run_mkfs(tree: Tree, out_path: str, workdir: str) -> None:
    """Write ``tree`` below workdir and build a JFFS2 image. Must run inside
    a single fakeroot session to keep ownership and special files."""
    root = os.path.join(workdir, "root")
    os.mkdir(root)
    write_tree(tree, root)
    subprocess.run(
        ["mkfs.jffs2", *MKFS_ARGS, "-d", root, "-o", out_path],
        check=True,
        capture_output=True,
    )


def stage_main(spec_path: str) -> int:
    """Entry point of the fakeroot child process."""
    with open(spec_path) as fh:
        spec = json.load(fh)
    with open(spec["dump"], "rb") as fh:
        dump = fh.read()
    opts = Options(**spec["options"])
    tree, report = patched_tree(dump, opts)
    run_mkfs(tree, spec["out"], spec["workdir"])
    with open(spec["report"], "w") as fh:
        json.dump(report, fh)
    return 0


def build_rootfs(dump_path: str, opts: Options) -> tuple[bytes, list[dict]]:
    for tool in ("fakeroot", "mkfs.jffs2"):
        if shutil.which(tool) is None:
            raise PatchError(f"required tool not found in PATH: {tool}")
    with tempfile.TemporaryDirectory(prefix="c212patch-") as work:
        spec = {
            "dump": os.path.abspath(dump_path),
            "options": asdict(opts),
            "out": os.path.join(work, "rootfs.jffs2"),
            "report": os.path.join(work, "report.json"),
            "workdir": work,
        }
        spec_path = os.path.join(work, "spec.json")
        with open(spec_path, "w") as fh:
            json.dump(spec, fh)
        env = dict(os.environ)
        pkg_parent = str(Path(__file__).resolve().parent.parent)
        env["PYTHONPATH"] = pkg_parent + os.pathsep + env.get("PYTHONPATH", "")
        res = subprocess.run(
            ["fakeroot", "--", sys.executable, "-m", "c212patch", "_stage", spec_path],
            env=env,
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            raise PatchError(f"rootfs build failed:\n{res.stdout}\n{res.stderr}")
        with open(spec["out"], "rb") as fh:
            jffs2 = fh.read()
        with open(spec["report"]) as fh:
            report = json.load(fh)
    if len(jffs2) > v.ROOTFS_SIZE:
        raise PatchError(f"rebuilt rootfs is {len(jffs2)} bytes, partition holds {v.ROOTFS_SIZE}")
    return jffs2, report
