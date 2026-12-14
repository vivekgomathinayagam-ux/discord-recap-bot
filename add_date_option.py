"""
add_date_option.py  —  adds a date option to the manual recap command.

AFTER THIS YOU CAN RUN
    !bgrecap                  -> today (New York time), same as before
    !bgrecap 2026-09-15       -> that specific trading day

  A backdated recap is anchored to 4:30 PM ET on the date you name, and the
  bot automatically widens how far back it reads so that day's messages are
  actually in the window. Dates more than 14 days back are refused, because
  the request gets very large.

  The scheduled 4:30 PM recap is not affected. Backdated runs never post to X
  and never ping @everyone.

HOW TO RUN
  Put this file in the bird-gang-recap-bot folder, then in Terminal:

      python3 add_date_option.py

  Backs up bot.py first. Safe to run more than once.
"""

import ast
import os
import re
import shutil
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
BOT = os.path.join(HERE, "bot.py")
STAMP = datetime.now().strftime("%Y%m%d_%H%M%S")
MARKER = "for_date=None"

NEW_MANUAL = '''async def manual_recap(ctx, date_str: str = None):
    """
    Manually trigger a recap.

    Usage:
        !bgrecap                -> today, New York time
        !bgrecap 2026-09-15     -> that specific day

    Running !bgrecap late at night is what produced a recap dated for a day
    that had barely started. Naming the date removes that trap.
    """
    for_date = None
    if date_str:
        try:
            for_date = datetime.strptime(date_str, "%Y-%m-%d").date()
        except ValueError:
            await ctx.send("Date must look like `2026-09-15`. Example: `!bgrecap 2026-09-15`")
            return

        today = datetime.now(TIMEZONE).date()
        if for_date > today:
            await ctx.send(f"{for_date} hasn't happened yet.")
            return
        if (today - for_date).days > 14:
            await ctx.send(f"{for_date} is too far back. Try a date within the last 14 days.")
            return

    label = f" for {for_date}" if for_date else ""
    await ctx.send(f"Generating recap{label}... this takes about 30 seconds.")
    await run_recap(target_channel_id=ctx.channel.id, for_date=for_date)
'''

OLD_RUNRECAP_HEAD = '''async def run_recap(target_channel_id: int = None, mention_everyone: bool = False, allow_x_post: bool = False):'''
NEW_RUNRECAP_HEAD = '''async def run_recap(target_channel_id: int = None, mention_everyone: bool = False, allow_x_post: bool = False, for_date=None):'''

OLD_NOW = '''    now = datetime.now(TIMEZONE)
    date_str = now.strftime("%B %d, %Y").upper()

    # Step 1: Gather messages from all channels
    print("[INFO] Reading analyst channels...")
    channel_data = await gather_all_channel_data()'''

NEW_NOW = '''    if for_date is None:
        now = datetime.now(TIMEZONE)
        hours = 72
    else:
        # A backdated recap is anchored to 4:30 PM ET on the day requested,
        # and the read window is widened by however long ago that was, so the
        # day's messages are actually inside it.
        now = datetime(for_date.year, for_date.month, for_date.day, 16, 30, tzinfo=TIMEZONE)
        elapsed_hours = (datetime.now(TIMEZONE) - now).total_seconds() / 3600
        hours = int(max(elapsed_hours, 0)) + 72

    date_str = now.strftime("%B %d, %Y").upper()

    # Step 1: Gather messages from all channels
    print(f"[INFO] Reading analyst channels (last {hours}h)...")
    channel_data = await gather_all_channel_data(hours=hours)'''

OLD_GATHER = "async def gather_all_channel_data() -> dict:"
NEW_GATHER = "async def gather_all_channel_data(hours: int = 72) -> dict:"

OLD_FETCH_CALL = "        messages = await fetch_channel_messages(channel_id)"
NEW_FETCH_CALL = "        messages = await fetch_channel_messages(channel_id, hours=hours)"


def die(msg):
    print(f"\nSTOPPED: {msg}")
    print("Nothing was changed.")
    sys.exit(1)


def main():
    if not os.path.exists(BOT):
        die("can't find bot.py in this folder.")

    src = open(BOT, encoding="utf-8").read()

    if MARKER in src:
        print("The date option is already installed. Nothing to do.")
        return

    checks = {
        "run_recap definition": OLD_RUNRECAP_HEAD,
        "the date/gather block inside run_recap": OLD_NOW,
        "gather_all_channel_data definition": OLD_GATHER,
        "the fetch_channel_messages call": OLD_FETCH_CALL,
    }
    for label, needle in checks.items():
        if needle not in src:
            die(f"couldn't find {label} in bot.py.")

    manual_re = re.compile(
        r"async def manual_recap\(ctx\):\n.*?\n    await run_recap\(target_channel_id=ctx\.channel\.id\)\n",
        re.DOTALL,
    )
    if not manual_re.search(src):
        die("couldn't find the manual_recap command in bot.py.")

    shutil.copy2(BOT, f"{BOT}.{STAMP}.bak")
    print(f"Backed up bot.py (bot.py.{STAMP}.bak)")

    src = src.replace(OLD_RUNRECAP_HEAD, NEW_RUNRECAP_HEAD, 1)
    src = src.replace(OLD_NOW, NEW_NOW, 1)
    src = src.replace(OLD_GATHER, NEW_GATHER, 1)
    src = src.replace(OLD_FETCH_CALL, NEW_FETCH_CALL, 1)
    src = manual_re.sub(lambda m: NEW_MANUAL, src, count=1)

    print("bot.py - run_recap now accepts a date")
    print("bot.py - the read window widens automatically for backdated recaps")
    print("bot.py - !bgrecap now takes an optional YYYY-MM-DD")

    try:
        ast.parse(src)
    except SyntaxError as e:
        die(f"the edited file would not be valid Python (line {e.lineno}: {e.msg}).")

    open(BOT, "w", encoding="utf-8").write(src)
    print("\nDone. Commit and push, then try:  !bgrecap 2026-09-15")
    print(f"To undo: cp bot.py.{STAMP}.bak bot.py")


if __name__ == "__main__":
    main()
