"""Print the next release version.

VERSION holds MAJOR.MINOR (e.g. "1.0"). The patch number comes from the existing git tags:
the highest vMAJOR.MINOR.N tag plus one, or 0 when that series has no tag yet. Nothing is
committed back to the repo, so local clones never diverge after a release.

To start a new minor or major series, edit VERSION (e.g. to "1.1") and push.
"""
import re
import subprocess
import sys
from pathlib import Path

base = Path(__file__).resolve().parent.parent.joinpath("VERSION").read_text().strip()
if not re.fullmatch(r"\d+\.\d+", base):
    sys.exit(f"VERSION must be MAJOR.MINOR, got {base!r}")

tags = subprocess.run(["git", "tag", "--list", f"v{base}.*"], capture_output=True, text=True,
                      check=True).stdout.split()
patches = [int(m.group(1)) for t in tags if (m := re.fullmatch(rf"v{re.escape(base)}\.(\d+)", t))]
print(f"{base}.{max(patches) + 1 if patches else 0}")
