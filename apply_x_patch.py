"""
apply_x_patch.py — makes the four edits to bot.py for you.

Run it once:   python3 apply_x_patch.py

It makes a timestamped backup first, and if any edit doesn't match
your file exactly it stops and changes NOTHING. Safe to run.
"""

import os
import re
import shutil
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(HERE, "bot.py")

EDITS = [
    (
        "1. import",
        "from dotenv import load_dotenv",
        "from dotenv import load_dotenv\nfrom x_poster import maybe_post_recap_to_x",
    ),
    (
        "2. run_recap signature",
        "async def run_recap(target_channel_id: int = None, mention_everyone: bool = False):",
        "async def run_recap(target_channel_id: int = None, mention_everyone: bool = False, allow_x_post: bool = False):",
    ),
    (
        "3. X hook at end of run_recap",
        '    print(f"[INFO] Recap posted to #{recap_channel.name} ({len(chunks)} message(s))")',
        '    print(f"[INFO] Recap posted to #{recap_channel.name} ({len(chunks)} message(s))")\n'
        "\n"
        "    # Cross-post to X only from the scheduled run, and only if the day's\n"
        "    # best trade cleared the threshold. Runs in a worker thread so the\n"
        "    # network calls don't freeze the Discord connection.\n"
        "    if allow_x_post:\n"
        "        await asyncio.to_thread(\n"
        "            maybe_post_recap_to_x, claude_client, CLAUDE_MODEL, recap_text, now\n"
        "        )",
    ),
    (
        "4. scheduler turns X on",
        # No leading spaces here on purpose: this substring is unique in the
        # file, and matching mid-line means whatever indentation you have is
        # preserved automatically.
        "await run_recap(mention_everyone=True)",
        "await run_recap(mention_everyone=True, allow_x_post=True)",
    ),
]


def main():
    if not os.path.exists(TARGET):
        sys.exit("ERROR: no bot.py in this folder. Run this from your bot folder.")

    if not os.path.exists(os.path.join(HERE, "x_poster.py")):
        sys.exit("ERROR: x_poster.py is missing from this folder. Add it first.")

    src = open(TARGET, "r", encoding="utf-8").read()

    if "maybe_post_recap_to_x" in src:
        sys.exit("Nothing to do — bot.py already has the X hook.")

    # Dry pass: confirm every edit matches exactly once BEFORE touching anything.
    problems = []
    for name, old, _ in EDITS:
        count = src.count(old)
        if count != 1:
            problems.append(f"  [{name}] found {count} matches, expected exactly 1")

    if problems:
        print("STOPPED — your bot.py doesn't look the way I expected.")
        print("Nothing was changed. Details:\n")
        print("\n".join(problems))
        print("\nSend this output back and I'll adjust the patch.")
        sys.exit(1)

    backup = os.path.join(HERE, f"bot_backup_{datetime.now():%Y%m%d_%H%M%S}.py")
    shutil.copy2(TARGET, backup)

    for name, old, new in EDITS:
        src = src.replace(old, new, 1)
        print(f"  applied: {name}")

    open(TARGET, "w", encoding="utf-8").write(src)

    # Make sure the result is still valid Python before declaring victory.
    import py_compile
    try:
        py_compile.compile(TARGET, doraise=True)
    except py_compile.PyCompileError as e:
        shutil.copy2(backup, TARGET)
        sys.exit(f"ERROR: result didn't compile, so I restored your backup.\n{e}")

    print(f"\nDone. Backup saved as {os.path.basename(backup)}")
    print("bot.py compiles cleanly.")


if __name__ == "__main__":
    main()
