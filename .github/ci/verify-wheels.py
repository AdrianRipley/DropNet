# SPDX-License-Identifier: GPL-3.0-or-later
"""Only allow the wheels reviewed for the desktop builds and virtual relay."""
import hashlib
from pathlib import Path
import sys

allowed = Path(__file__).with_name("wheels.sha256").read_text("ascii").splitlines()
files = list(Path(sys.argv[1]).iterdir())
if not files:
    sys.exit("No wheels downloaded")
for path in files:
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if path.suffix != ".whl" or f"{digest}  {path.name}" not in allowed:
        sys.exit(f"Unverified distribution: {path.name}")
