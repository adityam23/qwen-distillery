"""Installs the pandoc release the statement conversion is tested with (ADR-0049).

Usage: ``python tools/install_pandoc.py DIRECTORY`` puts the ``pandoc`` binary in ``DIRECTORY``.
The node image and CI both install pandoc through this script, so they run the same release,
checked against its digest.
"""

import hashlib
import io
import sys
import tarfile
import urllib.request
from pathlib import Path
from typing import Final

VERSION: Final = "3.7.0.2"
URL: Final = (
    f"https://github.com/jgm/pandoc/releases/download/{VERSION}/pandoc-{VERSION}-linux-amd64.tar.gz"
)
SHA256: Final = "8f8f67fdd540b6519326b0ac49d5c55c5d5d15e43920e80a086e02c8aff83268"


def install(directory: Path) -> Path:
    """Downloads the release, checks its digest and writes its ``pandoc`` binary to
    ``directory``."""
    with urllib.request.urlopen(URL, timeout=120) as response:
        archive: bytes = response.read()
    digest = hashlib.sha256(archive).hexdigest()
    if digest != SHA256:
        raise SystemExit(f"pandoc {VERSION}: sha256 {digest}, expected {SHA256}")
    member = f"pandoc-{VERSION}/bin/pandoc"
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        binary = tar.extractfile(member)
        if binary is None:
            raise SystemExit(f"pandoc {VERSION}: {member} is not in the archive")
        target = directory / "pandoc"
        directory.mkdir(parents=True, exist_ok=True)
        target.write_bytes(binary.read())
    target.chmod(0o755)
    return target


if __name__ == "__main__":
    print(install(Path(sys.argv[1])))
