"""Command line interface."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from pathlib import Path

from . import __version__, image, rootfs
from . import versions as v
from .jffs2 import JFFS2Error
from .patches import Options, PatchError, check_password


def _read(path: str) -> bytes:
    try:
        return Path(path).read_bytes()
    except OSError as exc:
        raise SystemExit(f"error: cannot read {path}: {exc}")


def _same_file(a: Path, b: Path) -> bool:
    try:
        if a.exists() and b.exists() and os.path.samefile(a, b):
            return True
    except OSError:
        pass
    return os.path.realpath(a) == os.path.realpath(b)


def cmd_check(args) -> int:
    dump = _read(args.dump)
    ident = image.identify(dump)
    print(f"size:          {ident.size} bytes")
    print(f"u-boot sha256: {ident.uboot_sha256}")
    print(f"kernel sha256: {ident.kernel_sha256}")
    print(f"qt_app sha256: {ident.qt_app_sha256}")
    if ident.match:
        print(f"supported:     {ident.match['name']}")
        return 0
    for p in ident.problems:
        print(f"error: {p}", file=sys.stderr)
    print("error: refusing unknown firmware", file=sys.stderr)
    return 2


def _resolve_password(args) -> str | None:
    if args.keep_root_password:
        return None
    given = [a for a in (args.root_password, args.root_password_file, args.root_password_prompt) if a not in (None, False)]
    if len(given) > 1:
        raise SystemExit("error: use only one of --root-password, --root-password-file, --root-password-prompt")
    if args.root_password_file is not None:
        try:
            with open(args.root_password_file, encoding="utf-8") as fh:
                pw = fh.readline().rstrip("\r\n")
        except (OSError, UnicodeDecodeError) as exc:
            raise SystemExit(f"error: cannot read {args.root_password_file}: {exc}")
    elif args.root_password_prompt:
        pw = getpass.getpass("New root password: ")
        if getpass.getpass("Repeat root password: ") != pw:
            raise SystemExit("error: passwords do not match")
    else:
        pw = args.root_password or ""
    try:
        check_password(pw)
    except PatchError as exc:
        raise SystemExit(f"error: {exc}")
    return pw


def _options(args) -> Options:
    if args.app_version is not None and not (0 < args.app_version < 10000):
        raise SystemExit("error: --app-version must be a positive integer below 10000")
    return Options(
        root_password=_resolve_password(args),
        keep_telnetd=args.keep_telnetd,
        gui_variant=args.gui_variant,
        app_version=args.app_version,
    )


def cmd_build(args) -> int:
    dump = _read(args.dump)
    ident = image.identify(dump)
    if not ident.match:
        for p in ident.problems:
            print(f"error: {p}", file=sys.stderr)
        print("error: refusing unknown firmware (run 'check' for details)", file=sys.stderr)
        return 2
    opts = _options(args)
    if opts.keep_telnetd and opts.root_password == "":
        print(
            "WARNING: --keep-telnetd together with an empty root password. The device tree has an\n"
            "WARNING: Ethernet MAC and /mm.sh configures eth0 (192.168.1.243). On board variants with\n"
            "WARNING: an RJ45 jack this is an unauthenticated root shell on your network.",
            file=sys.stderr,
        )
    outp = None
    if not args.dry_run:
        if not args.output:
            print("error: -o/--output is required", file=sys.stderr)
            return 2
        outp = Path(args.output)
        if _same_file(outp, Path(args.dump)):
            print("error: output path is the input dump, refusing to overwrite it", file=sys.stderr)
            return 2
        if not args.force:
            for t in (outp, Path(str(outp) + ".sha256"), Path(str(outp) + ".report.json")):
                if os.path.lexists(t):
                    print(f"error: {t} exists (use --force to overwrite)", file=sys.stderr)
                    return 2
        else:
            for t in (Path(str(outp) + ".sha256"), Path(str(outp) + ".report.json")):
                if _same_file(t, Path(args.dump)):
                    print(f"error: {t} is the input dump, refusing to overwrite it", file=sys.stderr)
                    return 2
    logo = None
    logo_info = None
    if args.logo:
        logo = _read(args.logo)
        try:
            logo_info = image.check_logo(logo)
        except image.ImageError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        for w in logo_info["warnings"]:
            print(f"warning: {w}", file=sys.stderr)
    try:
        if args.dry_run:
            _tree, changes = rootfs.patched_tree(dump, opts)
            print(json.dumps({"dry_run": True, "changes": changes}, indent=2))
            return 0
        jffs2, changes = rootfs.build_rootfs(args.dump, opts, image.sha256(dump))
        out = image.assemble(dump, jffs2, logo)
    except (PatchError, JFFS2Error, image.ImageError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    outp.write_bytes(out)
    digest = image.sha256(out)
    Path(str(outp) + ".sha256").write_text(f"{digest}  {outp.name}\n")
    report = {
        "tool_version": __version__,
        "input_sha256": image.sha256(dump),
        "output_sha256": digest,
        "output_bytes": len(out),
        "rootfs_jffs2_bytes": len(jffs2),
        "rootfs_free_bytes": v.ROOTFS_SIZE - len(jffs2),
        "logo": logo_info if logo else "unchanged",
        "changes": changes,
    }
    Path(str(outp) + ".report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(f"wrote {outp} ({len(out)} bytes)\nsha256 {digest}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="c212patch", description=__doc__)
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("check", help="identify a flash dump")
    c.add_argument("dump")
    c.set_defaults(func=cmd_check)

    b = sub.add_parser("build", help="build a patched flash image")
    b.add_argument("dump")
    b.add_argument("-o", "--output")
    b.add_argument(
        "--root-password",
        help="root password (default: empty). Visible in ps and shell history, prefer the file or prompt options",
    )
    b.add_argument("--root-password-file", metavar="FILE", help="read the root password from the first line of FILE")
    b.add_argument("--root-password-prompt", action="store_true", help="ask for the root password (twice)")
    b.add_argument("--keep-root-password", action="store_true", help="do not touch /etc/shadow")
    b.add_argument("--logo", help="replacement boot logo (JPEG, at most 1 MiB)")
    b.add_argument("--keep-telnetd", action="store_true", help="keep the telnetd start in /mm.sh")
    b.add_argument("--gui-variant", default="L116", help="GUI flag passed to qt_app (default L116 = menu with measuring tools; F113 = stock menu)")
    b.add_argument("--app-version", type=int, help="value for version in /opt/app_conf.ini (default: unchanged)")
    b.add_argument("--force", action="store_true", help="overwrite existing output files")
    b.add_argument("--dry-run", action="store_true", help="apply patches in memory only")
    b.set_defaults(func=cmd_build)

    s = sub.add_parser("_stage", help=argparse.SUPPRESS)
    s.add_argument("spec")
    s.set_defaults(func=lambda a: rootfs.stage_main(a.spec))
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)
