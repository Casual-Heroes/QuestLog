"""Compare every extracted path, mode and byte directly with the reviewed Git blobs."""
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryFile


def verify(root: Path, tree: Path) -> None:
    expected = {}
    for line in tree.read_text().splitlines():
        meta, _, name = line.partition("\t")
        mode, kind, blob = meta.split()
        if kind != "blob" or mode not in ("100644", "100755", "120000"):
            raise ValueError("Unsupported archive member")
        expected[name] = mode, blob
    found = {str(f.relative_to(root)) for f in root.rglob("*")
             if f.is_symlink() or not f.is_dir()}
    if found != set(expected):
        raise ValueError("Wrong archive membership")
    with TemporaryFile() as objects:
        subprocess.run(["git", "cat-file", "--batch"], check=True, stdout=objects,
                       input=b"".join(blob.encode() + b"\n" for _, blob in expected.values()))
        objects.seek(0)
        for name, (mode, blob) in expected.items():
            path = root / name
            if path.is_symlink():
                actual, data = "120000", os.fsencode(os.readlink(path))
            else:
                actual = "100755" if path.stat().st_mode & 0o111 else "100644"
                data = path.read_bytes()
            header = f"{blob} blob {len(data)}\n".encode()
            if (mode != actual or objects.readline() != header
                    or objects.read(len(data)) != data or objects.read(1) != b"\n"):
                raise ValueError(f"Archive mismatch: {name}")
    print("PASS extracted Git file modes and bytes", len(found))


if __name__ == "__main__":
    verify(Path(sys.argv[1]), Path(sys.argv[2]))
