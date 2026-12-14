"""
apply_card_patch.py — upgrades bot.py so it renders the daily card and
posts it to Discord, on top of the X hook you already applied.

Run it once:   python3 apply_card_patch.py

Backs up first. If anything doesn't match, it stops and changes NOTHING.
"""

import os
import shutil
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(HERE, "bot.py")

OLD_HOOK = """    # Cross-post to X only from the scheduled run, and only if the day's
    # best trade cleared the threshold. Runs in a worker thread so the
    # network calls don't freeze the Discord connection.
    if allow_x_post:
        await asyncio.to_thread(
            maybe_post_recap_to_x, claude_client, CLAUDE_MODEL, recap_text, now
        )"""

NEW_HOOK = """    # Build the daily card, post it to Discord, and cross-post to X if the
    # best trade cleared the threshold. Runs in a worker thread so the image
    # render and network calls don't freeze the Discord connection.
    result = await asyncio.to_thread(
        process_recap, claude_client, CLAUDE_MODEL, recap_text, now, allow_x_post
    )
    if result.get("card_path"):
        await recap_channel.send(file=discord.File(result["card_path"]))
        print("[INFO] Daily card posted to Discord")
    if result.get("reason"):
        print(f"[INFO] {result['reason']}")"""

EDITS = [
    (
        "1. import",
        "from x_poster import maybe_post_recap_to_x",
        "from x_poster import process_recap",
    ),
    ("2. card + X hook", OLD_HOOK, NEW_HOOK),
]

REQUIRED_FILES = ["x_poster.py", "card_render.py", "card_template.png"]


def main():
    if not os.path.exists(TARGET):
        sys.exit("ERROR: no bot.py here. Run this from your bot folder.")

    missing = [f for f in REQUIRED_FILES if not os.path.exists(os.path.join(HERE, f))]
    if missing:
        sys.exit("ERROR: these files must be in this folder first:\n  " + "\n  ".join(missing))

    src = open(TARGET, encoding="utf-8").read()

    if "process_recap" in src:
        sys.exit("Nothing to do — bot.py already has the card hook.")

    problems = []
    for name, old, _ in EDITS:
        n = src.count(old)
        if n != 1:
            problems.append(f"  [{name}] found {n} matches, expected 1")
    if problems:
        print("STOPPED — bot.py doesn't look the way I expected.")
        print("Nothing was changed. Details:\n")
        print("\n".join(problems))
        print("\nSend this output back and I'll adjust.")
        sys.exit(1)

    backup = os.path.join(HERE, f"bot_backup_{datetime.now():%Y%m%d_%H%M%S}.py")
    shutil.copy2(TARGET, backup)

    for name, old, new in EDITS:
        src = src.replace(old, new, 1)
        print(f"  applied: {name}")

    open(TARGET, "w", encoding="utf-8").write(src)

    import py_compile
    try:
        py_compile.compile(TARGET, doraise=True)
    except py_compile.PyCompileError as e:
        shutil.copy2(backup, TARGET)
        sys.exit(f"ERROR: result didn't compile, backup restored.\n{e}")

    print(f"\nDone. Backup saved as {os.path.basename(backup)}")
    print("bot.py compiles cleanly.")


if __name__ == "__main__":
    main()
