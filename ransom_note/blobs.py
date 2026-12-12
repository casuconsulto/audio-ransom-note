"""content-addressed blob store: blobs/<sha256>.<ext> (spec §4.1).

the stem is just the binary representation; identical audio ingested twice is
stored once. blobs/ is gitignored — audio never enters git (spec §11).
"""
import hashlib
import shutil
from pathlib import Path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class BlobStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def path_for(self, sha256: str, ext: str) -> Path:
        return self.root / f"{sha256}.{ext.lstrip('.')}"

    def put_file(self, src: Path, ext: str | None = None) -> tuple[str, Path, bool]:
        """store src by hash. returns (sha256, blob_path, already_existed)."""
        src = Path(src)
        sha = sha256_file(src)
        dest = self.path_for(sha, ext or src.suffix)
        if dest.exists():
            return sha, dest, True
        tmp = dest.with_suffix(dest.suffix + ".tmp")
        shutil.copyfile(src, tmp)
        tmp.replace(dest)  # atomic-ish: no half-written blob under its hash
        return sha, dest, False

    def put_bytes(self, data: bytes, ext: str) -> tuple[str, Path, bool]:
        sha = hashlib.sha256(data).hexdigest()
        dest = self.path_for(sha, ext)
        if dest.exists():
            return sha, dest, True
        tmp = dest.with_suffix(dest.suffix + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(dest)
        return sha, dest, False
