"""
fix_x_poster_py39.py — makes x_poster.py run on Python 3.9.

Run once, from your bot folder:

    python3 fix_x_poster_py39.py

What it does: adds one line near the top of x_poster.py. That line tells
Python to stop evaluating type hints as it reads the file, which is what
Python 3.9 was choking on. It changes nothing about how the bot behaves,
on your Mac or on Railway.

It makes a timestamped backup first, and if the file doesn't look the way
it expects, it stops and changes nothing.
"""

import os
import shutil
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(HERE, "x_poster.py")

NEW_LINE = "from __future__ import annotations\n"
ANCHOR = "import os\n"


def main():
    if not os.path.exists(TARGET):
        sys.exit("ERROR: no x_poster.py in this folder. Run this from your bot folder.")

    src = open(TARGET, "r", encoding="utf-8").read()

    if "from __future__ import annotations" in src:
        sys.exit("Nothing to do — x_poster.py already has the fix.")

    count = src.count(ANCHOR)
    if count != 1:
        sys.exit(
            f"STOPPED — expected to find 'import os' exactly once, found {count}.\n"
            "Nothing was changed. Send me this message and I'll take a look."
        )

    backup = os.path.join(
        HERE, f"x_poster_backup_{datetime.now():%Y%m%d_%H%M%S}.py"
    )
    shutil.copy2(TARGET, backup)

    patched = src.replace(ANCHOR, NEW_LINE + "\n" + ANCHOR, 1)

    with open(TARGET, "w", encoding="utf-8") as f:
        f.write(patched)

    print(f"Backup saved: {os.path.basename(backup)}")
    print("Added 1 line to x_poster.py.")
    print("\nNow run:  python3 test_x_dryrun.py")


main()
