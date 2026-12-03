"""Make a new app from the template.

  python new_app.py tank-vote "Tank Vote"

Creates apps/tank-vote/ with app.json, logic.py and overlay.html. Restart the
kit and it shows up on the dashboard.
"""

import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    app_id = sys.argv[1].lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,40}", app_id):
        sys.exit("Use lowercase letters, numbers and dashes for the app id, like tank-vote")
    name = sys.argv[2] if len(sys.argv) > 2 else app_id.replace("-", " ").title()
    cmd = app_id.split("-")[0]
    dest = ROOT / "apps" / app_id
    if dest.exists():
        sys.exit(f"apps/{app_id} already exists")
    shutil.copytree(ROOT / "templates" / "basic", dest)
    for f in dest.iterdir():
        f.write_text(f.read_text(encoding="utf-8").replace("__NAME__", name).replace("__CMD__", cmd),
                     encoding="utf-8")
    print(f"Made apps/{app_id}. Restart the kit to load it. Chat command: !{cmd}")


if __name__ == "__main__":
    main()
