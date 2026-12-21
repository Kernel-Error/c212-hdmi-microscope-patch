"""In-memory file tree model shared by the JFFS2 reader and the rootfs builder."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass
class Entry:
    kind: str  # d f l p c b s
    mode: int  # permission bits incl. setuid/setgid/sticky (no type bits)
    uid: int = 0
    gid: int = 0
    mtime: int = 0
    data: bytes = b""
    target: str = ""
    rdev: int = 0


class Tree:
    """Mapping of relative POSIX paths to entries. The root directory is ''."""

    def __init__(self) -> None:
        self.entries: dict[str, Entry] = {}

    def __contains__(self, path: str) -> bool:
        return path in self.entries

    def __getitem__(self, path: str) -> Entry:
        return self.entries[path]

    def __setitem__(self, path: str, entry: Entry) -> None:
        self.entries[path] = entry

    def paths(self) -> list[str]:
        return sorted(self.entries)

    def read(self, path: str) -> bytes:
        e = self.entries[path]
        if e.kind != "f":
            raise ValueError(f"{path} is not a regular file")
        return e.data

    def write(self, path: str, data: bytes) -> None:
        e = self.entries[path]
        if e.kind != "f":
            raise ValueError(f"{path} is not a regular file")
        e.data = data


def write_tree(tree: Tree, root: str | os.PathLike) -> None:
    """Materialise the tree below ``root``.

    Ownership, device nodes and exact modes only stick when this runs inside a
    fakeroot session; as a normal user chown failures are ignored.
    """
    root = str(root)
    paths = sorted(tree.entries, key=lambda p: (p.count("/") + 1 if p else 0, p))
    dir_fixups: list[str] = []
    for p in paths:
        e = tree.entries[p]
        full = os.path.join(root, p) if p else root
        if e.kind == "d":
            if p:
                os.makedirs(full, mode=0o755, exist_ok=True)
            os.chmod(full, 0o755)
            dir_fixups.append(p)
            continue
        if e.kind == "f":
            with open(full, "wb") as fh:
                fh.write(e.data)
        elif e.kind == "l":
            os.symlink(e.target, full)
        elif e.kind == "p":
            os.mkfifo(full, 0o600)
        elif e.kind in ("c", "b"):
            typ = 0o020000 if e.kind == "c" else 0o060000
            os.mknod(full, typ | 0o600, e.rdev)
        else:
            continue  # sockets and unknown types are dropped
        _apply_meta(full, e)
    for p in sorted(dir_fixups, key=lambda p: -(p.count("/") + 1 if p else 0)):
        full = os.path.join(root, p) if p else root
        _apply_meta(full, tree.entries[p])


def _apply_meta(full: str, e: Entry) -> None:
    try:
        os.chown(full, e.uid, e.gid, follow_symlinks=False)
    except PermissionError:
        pass
    if e.kind != "l":
        os.chmod(full, e.mode)
    try:
        os.utime(full, (e.mtime, e.mtime), follow_symlinks=False)
    except OSError:
        pass
