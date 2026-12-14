"""
apply_exclude_patch.py — keeps HAL out of the recap entirely.

Removing HAL's channel with !bgremovechannel stops the bot reading that
channel, which covers most of it. This closes the rest: if HAL's bot also
posts into a channel that IS monitored, or another analyst relays his
calls, his trades would still reach the recap.

This adds a blocklist applied in three places:
  1. Messages authored by a blocked source are dropped at fetch time,
     in every channel, before anything reaches Claude.
  2. A monitored channel whose analyst is blocked is skipped entirely,
     so a stale channels_config.json entry can't bring him back.
  3. The prompt is told never to report a blocked source's trades.

Controlled by EXCLUDED_SOURCES in .env / Railway. Default "HAL".
Comma-separate for more than one. Set it to blank to disable.

Run it once:   python3 apply_exclude_patch.py
Backs up first. If anything doesn't match, nothing changes.
"""

import os
import shutil
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(HERE, "bot.py")

CFG_OLD = 'CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-sonnet-4-20250514")'

CFG_NEW = '''CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-sonnet-4-20250514")

# Sources whose messages and trades never appear in the recap, in ANY
# channel. Removing a channel from the config stops that channel being
# read; this also catches a blocked bot posting into channels that ARE
# monitored, and analysts relaying its calls.
EXCLUDED_SOURCES = [
    s.strip().lower()
    for s in os.getenv("EXCLUDED_SOURCES", "HAL").split(",")
    if s.strip()
]


def is_excluded_source(name: str) -> bool:
    """
    True if this display name belongs to a blocked source.

    Matches the whole name or a name that starts with it followed by a
    separator, so "HAL" catches "HAL", "HAL 9000" and "HAL-bot" without
    catching an unrelated "Halloway".
    """
    if not name:
        return False
    low = name.strip().lower()
    for bad in EXCLUDED_SOURCES:
        if low == bad or low.startswith(bad + " ") or low.startswith(bad + "-") \\
                or low.startswith(bad + "_") or low.startswith(bad + "."):
            return True
    return False'''

FETCH_OLD = '''            # Skip command invocations (!recap, !status, etc.)
            if msg.content.startswith("!"):
                continue'''

FETCH_NEW = '''            # Skip command invocations (!recap, !status, etc.)
            if msg.content.startswith("!"):
                continue

            # Drop blocked sources before anything reaches Claude. Done here
            # rather than in the prompt so an excluded source's trades cannot
            # leak in even if the model is asked about them.
            if is_excluded_source(msg.author.display_name):
                continue'''

GATHER_OLD = '''        channel_id = int(channel_id_str)
        analyst_name = analyst_info["name"]
        emoji = analyst_info.get("emoji", "📊")'''

GATHER_NEW = '''        channel_id = int(channel_id_str)
        analyst_name = analyst_info["name"]
        emoji = analyst_info.get("emoji", "📊")

        # Skip a whole channel whose analyst is blocked, so a leftover
        # channels_config.json entry can't put them back in the recap.
        if is_excluded_source(analyst_name):
            print(f"[INFO] Skipping excluded source: {analyst_name}")
            continue'''

PROMPT_OLD = "WHAT TO EXCLUDE:"

PROMPT_NEW = '''EXCLUDED SOURCES:
Some analysts have been removed from this server's recap. Their messages are stripped out before you see them, so you should not encounter them. If a removed analyst is nonetheless referenced — quoted, relayed, or mentioned by another analyst — do not give them a section, do not report their trades, and do not count their results in any tally. Report only the analysts who have their own section in the data you were given.

WHAT TO EXCLUDE:'''

EDITS = [
    ("blocklist config", CFG_OLD, CFG_NEW),
    ("filter messages by author", FETCH_OLD, FETCH_NEW),
    ("skip blocked channels", GATHER_OLD, GATHER_NEW),
    ("prompt exclusion rule", PROMPT_OLD, PROMPT_NEW),
]


def main():
    if not os.path.exists(TARGET):
        sys.exit("ERROR: no bot.py here. Run this from your bot folder.")

    src = open(TARGET, encoding="utf-8").read()

    if "EXCLUDED_SOURCES" in src:
        sys.exit("Nothing to do — the blocklist is already there.")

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
        sys.exit(f"ERROR: didn't compile, backup restored.\n{e}")

    print(f"\nDone. Backup saved as {os.path.basename(backup)}")
    print("bot.py compiles cleanly.")
    print("\nAlso run this in Discord so the channel stops being read at all:")
    print("    !bgremovechannel #hal-channel-name")


if __name__ == "__main__":
    main()
