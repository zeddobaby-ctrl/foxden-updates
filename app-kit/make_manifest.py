"""Rebuild kit-manifest.json after changing kit files (run before committing a kit release).

FoxDen Switcher's "Install / update kit" button downloads every file listed here and
checks it against its sha256. Bump KIT_VERSION in foxkit.py when you release.
"""

import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SKIP_DIRS = {"data", "__pycache__"}
SKIP_FILES = {"config.json", "kit-manifest.json", ".gitignore"}


def main():
    version = re.search(r'KIT_VERSION = "([^"]+)"', (ROOT / "foxkit.py").read_text(encoding="utf-8")).group(1)
    files = []
    for path in sorted(ROOT.rglob("*")):
        rel = path.relative_to(ROOT)
        if path.is_dir() or SKIP_DIRS & set(rel.parts) or rel.name in SKIP_FILES or rel.suffix in (".tmp", ".pyc"):
            continue
        files.append({"path": rel.as_posix(), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    (ROOT / "kit-manifest.json").write_text(json.dumps({"version": version, "files": files}, indent=2) + "\n",
                                            encoding="utf-8")
    print(f"kit-manifest.json: v{version}, {len(files)} files")


if __name__ == "__main__":
    main()
