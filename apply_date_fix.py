"""
apply_date_fix.py — fixes the two data bugs in bot.py.

Run once, from your bot folder:

    python3 apply_date_fix.py

BUG 1 — the date was being thrown away.
Every message was stamped with a bare clock time in UTC, so a trade from
Tuesday looked identical to one from today. That is why HAL showed a trade
it never took and Neo showed extra plays. Messages now carry the weekday,
the date, Eastern time, and a [TODAY] tag.

BUG 2 — today's screenshots were being dropped.
Only the first 20 images were sent to Claude, collected oldest-first from
the top of the channel list. Three days of XImEs screenshots filled all 20
slots before today's ever got a look. Today's screenshots now get the
budget first.

Makes a timestamped backup first. If any edit does not match your file
exactly once, it stops and changes NOTHING.
"""

import os
import shutil
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(HERE, "bot.py")

EDITS = [
    (
        "1. fetch_channel_messages accepts today",
        "async def fetch_channel_messages(channel_id: int, hours: int = 72) -> list[dict]:",
        "async def fetch_channel_messages(channel_id: int, hours: int = 72, today=None) -> list[dict]:",
    ),
    (
        "2. real dates on every message",
        '            if content.strip() or image_urls:\n'
        '                messages.append({\n'
        '                    "author": msg.author.display_name,\n'
        '                    "content": content.strip(),\n'
        '                    "timestamp": msg.created_at.strftime("%I:%M %p"),\n'
        '                    "is_bot": msg.author.bot,\n'
        '                    "images": image_urls\n'
        '                })',
        '            if content.strip() or image_urls:\n'
        '                # discord.py hands back UTC. Convert to the recap timezone and\n'
        '                # keep the DATE -- a bare clock time makes Tuesday\'s trade look\n'
        '                # exactly like today\'s, which is how trades that never happened\n'
        '                # end up in the recap.\n'
        '                local_dt = msg.created_at.astimezone(TIMEZONE)\n'
        '                is_today = today is not None and local_dt.date() == today.date()\n'
        '                stamp = local_dt.strftime("%a %b %d %I:%M %p")\n'
        '                if is_today:\n'
        '                    stamp += " [TODAY]"\n'
        '                messages.append({\n'
        '                    "author": msg.author.display_name,\n'
        '                    "content": content.strip(),\n'
        '                    "timestamp": stamp,\n'
        '                    "is_today": is_today,\n'
        '                    "is_bot": msg.author.bot,\n'
        '                    "images": image_urls\n'
        '                })',
    ),
    (
        "3. gather_all_channel_data accepts today",
        "async def gather_all_channel_data(hours: int = 72) -> dict:",
        "async def gather_all_channel_data(hours: int = 72, today=None) -> dict:",
    ),
    (
        "4. pass today down to the fetcher",
        "        messages = await fetch_channel_messages(channel_id, hours=hours)",
        "        messages = await fetch_channel_messages(channel_id, hours=hours, today=today)",
    ),
    (
        "5. tag each image with its day",
        '                    images.append({"label": label, "url": url})',
        '                    images.append({\n'
        '                        "label": label,\n'
        '                        "url": url,\n'
        '                        "is_today": msg.get("is_today", False),\n'
        '                    })',
    ),
    (
        "6. run_recap tells the gatherer what day it is",
        "    channel_data = await gather_all_channel_data(hours=hours)",
        "    channel_data = await gather_all_channel_data(hours=hours, today=now)",
    ),
    (
        "7. today's screenshots get the image budget first",
        "    MAX_IMAGES = 20\n"
        "    all_images = []\n"
        "    for analyst_name, data in channel_data.items():\n"
        "        for img in data.get(\"images\", []):\n"
        "            if len(all_images) < MAX_IMAGES:\n"
        "                all_images.append(img)",
        "    MAX_IMAGES = 20\n"
        "    todays_images = []\n"
        "    older_images = []\n"
        "    for analyst_name, data in channel_data.items():\n"
        "        for img in data.get(\"images\", []):\n"
        "            if img.get(\"is_today\"):\n"
        "                todays_images.append(img)\n"
        "            else:\n"
        "                older_images.append(img)\n"
        "    # Today's screenshots always get the budget first. Older ones exist\n"
        "    # only to supply cost basis, so they fill leftover slots or none.\n"
        "    all_images = (todays_images + older_images)[:MAX_IMAGES]\n"
        "    if len(todays_images) > MAX_IMAGES:\n"
        "        print(\n"
        "            f\"[WARNING] {len(todays_images)} screenshots posted today but only \"\n"
        "            f\"{MAX_IMAGES} can be sent. Some of today's images were not read.\"\n"
        "        )",
    ),
]


def main():
    if not os.path.exists(TARGET):
        sys.exit("ERROR: no bot.py in this folder. Run this from your bot folder.")

    src = open(TARGET, "r", encoding="utf-8").read()

    if '"is_today": is_today' in src:
        sys.exit("Nothing to do — bot.py already has this fix.")

    problems = []
    for name, old, _ in EDITS:
        count = src.count(old)
        if count != 1:
            problems.append(f"  [{name}] found {count} matches, expected exactly 1")

    if problems:
        print("STOPPED — your bot.py doesn't look the way I expected.")
        print("Nothing was changed. Send me these lines:\n")
        print("\n".join(problems))
        sys.exit(1)

    backup = os.path.join(HERE, f"bot_backup_{datetime.now():%Y%m%d_%H%M%S}.py")
    shutil.copy2(TARGET, backup)

    for _, old, new in EDITS:
        src = src.replace(old, new, 1)

    with open(TARGET, "w", encoding="utf-8") as f:
        f.write(src)

    print(f"Backup saved: {os.path.basename(backup)}")
    print(f"Applied {len(EDITS)} edits to bot.py.\n")
    print("Next:")
    print("  1. python3 -c \"import ast;ast.parse(open('bot.py').read());print('bot.py is valid')\"")
    print("  2. git diff bot.py")
    print("  3. In Discord: !bgrecap")


main()
