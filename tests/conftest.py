import os
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _need(tool):
    return shutil.which(tool) is not None


requires_jffs2_tools = pytest.mark.skipif(
    not (_need("fakeroot") and _need("mkfs.jffs2")), reason="fakeroot/mkfs.jffs2 missing"
)


@pytest.fixture(scope="session")
def dump_path():
    p = os.environ.get("C212_DUMP")
    if not p or not Path(p).is_file():
        pytest.skip("C212_DUMP not set")
    return p


@pytest.fixture(scope="session")
def dump_bytes(dump_path):
    return Path(dump_path).read_bytes()


@pytest.fixture(scope="session")
def dump_tree(dump_bytes):
    from c212patch.image import rootfs_tree

    return rootfs_tree(dump_bytes)


FAKEROOT_SCRIPT = r"""
set -e
cd "$1"
mkdir -p tree/etc tree/opt tree/dir/sub
printf 'hello world\n' > tree/etc/hello.txt
python3 -c "import sys; sys.stdout.buffer.write(b'abcabcabc' * 5000)" > tree/opt/compressible.bin
head -c 20000 /dev/urandom > tree/opt/random.bin
python3 -c "
import sys
sys.stdout.buffer.write(bytes((i * 7) % 256 for i in range(3000)) * 3)" > tree/opt/pattern.bin
ln -s hello.txt tree/etc/link
ln -s ../etc/hello.txt tree/dir/sub/link2
mkfifo tree/opt/fifo
chmod 640 tree/etc/hello.txt
chmod 4755 tree/opt/random.bin
chown 6007:6007 tree/etc/hello.txt tree/opt tree/dir
chown 0:0 tree/opt/random.bin
mkfs.jffs2 -l -e 0x10000 -d tree -o out.jffs2
"""


@pytest.fixture(scope="session")
def small_jffs2(tmp_path_factory):
    if not (_need("fakeroot") and _need("mkfs.jffs2")):
        pytest.skip("fakeroot/mkfs.jffs2 missing")
    d = tmp_path_factory.mktemp("jffs2")
    script = d / "make.sh"
    script.write_text(FAKEROOT_SCRIPT)
    subprocess.run(["fakeroot", "--", "sh", str(script), str(d)], check=True, capture_output=True)
    return (d / "out.jffs2").read_bytes(), d / "tree"
