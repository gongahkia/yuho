from collections.abc import Mapping
from os import fsync, link
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


def publish_zip(path: Path, files: Mapping[str, bytes]) -> None:
    """Publish a complete, owner-only archive without replacing an existing file."""
    with NamedTemporaryFile(dir=path.parent, prefix=".yuho-") as staged:
        with ZipFile(staged, "w") as bundle:
            for name, payload in files.items():
                entry = ZipInfo(name)
                entry.create_system = 3
                entry.external_attr = 0o100600 << 16
                bundle.writestr(entry, payload, compress_type=ZIP_DEFLATED)
        staged.flush()
        fsync(staged.fileno())
        link(staged.name, path)
