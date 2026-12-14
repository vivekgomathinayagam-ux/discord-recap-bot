"""
apply_fix_patch.py — removes the Discord card posting.

After this, the card is built only for X, and only when X is switched on.
Nothing extra ever appears in your Discord channel.

Run it once:   python3 apply_fix_patch.py
"""

import os
import shutil
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(HERE, "bot.py")

OLD = """    # Build the daily card, post it to Discord, and cross-post to X if the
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

NEW = """    # Build the card and cross-post to X. The card is NEVER sent to Discord.
    # While X_ENABLED is false this call returns immediately and does nothing
    # at all: no API call, no image render, no post. Runs in a worker thread
    # so it can't freeze the Discord connection.
    if allow_x_post:
        result = await asyncio.to_thread(
            process_recap, claude_client, CLAUDE_MODEL, recap_text, now, True
        )
        if result.get("reason"):
            print(f"[X][INFO] {result['reason']}")"""


def main():
    if not os.path.exists(TARGET):
        sys.exit("ERROR: no bot.py here. Run this from your bot folder.")

    src = open(TARGET, encoding="utf-8").read()

    if "card is NEVER sent to Discord" in src:
        sys.exit("Nothing to do — already fixed.")

    n = src.count(OLD)
    if n != 1:
        print("STOPPED — bot.py doesn't look the way I expected.")
        print(f"Nothing was changed. Found {n} matches, expected 1.")
        print("\nSend this output back and I'll adjust.")
        sys.exit(1)

    backup = os.path.join(HERE, f"bot_backup_{datetime.now():%Y%m%d_%H%M%S}.py")
    shutil.copy2(TARGET, backup)
    open(TARGET, "w", encoding="utf-8").write(src.replace(OLD, NEW, 1))
    print("  applied: card no longer posts to Discord")

    import py_compile
    try:
        py_compile.compile(TARGET, doraise=True)
    except py_compile.PyCompileError as e:
        shutil.copy2(backup, TARGET)
        sys.exit(f"ERROR: didn't compile, backup restored.\n{e}")

    print(f"\nDone. Backup saved as {os.path.basename(backup)}")
    print("bot.py compiles cleanly.")


if __name__ == "__main__":
    main()
