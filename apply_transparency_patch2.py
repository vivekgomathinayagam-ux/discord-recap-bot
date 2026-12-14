"""
apply_transparency_patch2.py — makes failed swings visible.
Rebuilt to match the bot.py you are actually running.

WHAT CHANGED FROM THE FIRST VERSION
Your fetch function had already been upgraded: it reads 72 hours instead
of 24, pulls up to 2000 messages, and stamps every message with its date
plus a [TODAY] marker on today's. The first patch tried to add all of
that again and stopped, correctly, rather than fighting your code.

So the message-fetching half of the fix already exists. What is left is
the half that actually hides the losses:

  * The prompt says "swing traders carry it as open", so a swing that
    goes bad is carried as open forever, never resolves into a loss, and
    then falls out of the window entirely. Winners close and get
    reported; losers get carried, then forgotten. That bias is written
    into the instructions.
  * Nothing told the model to bracket a position across days, so an exit
    posted today for an entry from Thursday had no cost basis and got
    dropped under the "cannot determine a result" rule.
  * The length limit said to cut detail when running long, which lets a
    busy day quietly drop its losses to fit.
  * The card took the top 8 by percentage, so on a day with more than 8
    trades the losses sorted off the bottom. The card was cleaner than
    the recap, and the card is the public one.

Also bumps the lookback from 72 hours to 120 (5 days) so week-long
swings can still be matched to their entry, and makes it tunable from
Railway with SWING_LOOKBACK_HOURS.

Run it once:   python3 apply_transparency_patch2.py
Backs up first. If anything doesn't match, nothing changes.
"""

import os
import shutil
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))

# ══════════════════════════ bot.py ══════════════════════════

CFG_OLD = 'CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-sonnet-4-20250514")'

CFG_NEW = '''CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-sonnet-4-20250514")

# How far back to read messages. The recap still reports on today, but it
# needs older messages to find the ENTRY of a swing being closed today.
# A swing opened last Tuesday and stopped out this Monday has no cost
# basis without them, so it gets dropped — and dropped trades are far
# more often losers, because a winning swing is usually closed and
# announced the same day it runs.
# Raise for longer swings, lower to cut token cost.
SWING_LOOKBACK_HOURS = int(os.getenv("SWING_LOOKBACK_HOURS", "120"))   # 5 days'''

SIG_OLD = "async def fetch_channel_messages(channel_id: int, hours: int = 72, today=None) -> list[dict]:"
SIG_NEW = "async def fetch_channel_messages(channel_id: int, hours: int = None, today=None) -> list[dict]:"

CUTOFF_OLD = """    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    messages = []"""

CUTOFF_NEW = """    # Default comes from SWING_LOOKBACK_HOURS so it can be tuned from
    # Railway without a code change. An explicit hours= still wins.
    lookback = SWING_LOOKBACK_HOURS if hours is None else hours
    cutoff = datetime.now(timezone.utc) - timedelta(hours=lookback)
    messages = []"""

# ───────────────────── prompt edits ─────────────────────

CARRY_OLD = "(day-trade-only analysts are closed at EOD; swing traders carry it as open)."
CARRY_NEW = ("(day-trade-only analysts are closed at EOD; swing traders carry it as open AND it must appear "
             "in the STILL OPEN line at the end of the recap — a carried position is never simply omitted).")

LEN_OLD = "If your draft is running long, cut detail, don't cut analysts."
LEN_NEW = ("If your draft is running long, cut detail, don't cut analysts. NEVER cut a losing trade, a stopped-out "
           "trade, or an open losing position to save space — cut winners' commentary first, then quotes, then "
           "colour. Length is never a reason to publish a day that looks better than it was.")

SWING_ANCHOR = "EMOJI CODING — MANDATORY, NON-NEGOTIABLE:"

SWING_SECTION = '''SWING AND MULTI-DAY POSITIONS — LOSSES MUST NOT DISAPPEAR:
The transcript covers several days, not just today. Every message carries its date, and messages from today are marked [TODAY]. Messages without [TODAY] are from earlier days. They are in the transcript for one reason: so you can find the ENTRY of a position that is being closed today.

Bracket across days. An exit posted today for a contract opened three days ago is ONE bracket, and its net percentage is computed from that original entry, not from today's messages alone.

Report a position on the day it CLOSES, using its whole lifecycle across every day it appears. Once a position has been reported as closed, do not report it again on a later day.

Two checks before you finish:
1. Is there an entry on an earlier day whose exit appears in a [TODAY] message, that you have not reported? That is a dropped trade.
2. Is there a position opened on an earlier day, never closed, that does not appear anywhere in this recap? That is a hidden open position.
Both of these overwhelmingly hide LOSSES rather than wins. A winning swing is usually closed and announced loudly the same day it runs; a losing one bleeds out quietly across several days and is the one that goes missing. If something seems to be missing, assume it is a loss and go find it.

STILL OPEN LINE — REQUIRED:
End the recap, just before the NFA line, with every swing position that has been opened and not yet closed:
  📂 STILL OPEN — $TSLA 400C 11/21 (entry 4.20, opened 10/6) · $NVDA 190C 12/19 (entry 2.80, opened 10/8)
Include positions that are currently underwater. A position carried at a loss is the single most important thing on this recap to keep visible, because it is the one most likely to be quietly forgotten. If nothing is open, write "📂 STILL OPEN — none".

'''

HAL_OLD = "🦍 Golem, 👽 HAL, 🔮 RichyDubz"
HAL_NEW = "🦍 Golem, 🔮 RichyDubz"

BOT_EDITS = [
    ("tunable lookback setting", CFG_OLD, CFG_NEW),
    ("fetch uses the setting", SIG_OLD, SIG_NEW),
    ("lookback 72h -> 120h", CUTOFF_OLD, CUTOFF_NEW),
    ("carried positions stay visible", CARRY_OLD, CARRY_NEW),
    ("length never cuts losses", LEN_OLD, LEN_NEW),
    ("swing tracking section", SWING_ANCHOR, SWING_SECTION + SWING_ANCHOR),
    ("remove HAL from emoji list", HAL_OLD, HAL_NEW),
]

# ══════════════════════ x_poster.py ══════════════════════

XP_ROWS_OLD = "rows=trades[: card_render.MAX_ROWS],"
XP_ROWS_NEW = "rows=card_render.select_rows(trades),"

XP_PROMPT_OLD = "- Sort highest percentage first."
XP_PROMPT_NEW = """- Sort highest percentage first.
- Include losing trades and stopped-out trades. Do NOT return winners only.
  The card is meant to show the real day, big losses included."""

XP_EDITS = [
    ("card shows wins and losses", XP_ROWS_OLD, XP_ROWS_NEW),
    ("extract losses too", XP_PROMPT_OLD, XP_PROMPT_NEW),
]


def check(path, edits, label):
    if not os.path.exists(path):
        return [f"{label}: file not found"]
    src = open(path, encoding="utf-8").read()
    return [f"{label}: [{name}] found {src.count(old)} matches, expected 1"
            for name, old, _ in edits if src.count(old) != 1]


def main():
    bot = os.path.join(HERE, "bot.py")
    xp = os.path.join(HERE, "x_poster.py")
    cr = os.path.join(HERE, "card_render.py")

    if not os.path.exists(cr):
        sys.exit("ERROR: card_render.py is missing from this folder.")
    if "def select_rows" not in open(cr, encoding="utf-8").read():
        sys.exit("ERROR: card_render.py is the old version.\n"
                 "       Replace it with the updated one, then rerun.")

    src = open(bot, encoding="utf-8").read()
    if "SWING_LOOKBACK_HOURS" in src:
        sys.exit("Nothing to do — this patch is already applied.")

    problems = check(bot, BOT_EDITS, "bot.py") + check(xp, XP_EDITS, "x_poster.py")
    if problems:
        print("STOPPED — files don't look the way I expected.")
        print("Nothing was changed. Details:\n")
        print("\n".join("  " + p for p in problems))
        print("\nSend this output back and I'll adjust.")
        sys.exit(1)

    stamp = f"{datetime.now():%Y%m%d_%H%M%S}"
    for path, edits in ((bot, BOT_EDITS), (xp, XP_EDITS)):
        base = os.path.basename(path)[:-3]
        shutil.copy2(path, os.path.join(HERE, f"{base}_backup_{stamp}.py"))
        s = open(path, encoding="utf-8").read()
        for name, old, new in edits:
            s = s.replace(old, new, 1)
            print(f"  applied: {os.path.basename(path)} — {name}")
        open(path, "w", encoding="utf-8").write(s)

    import py_compile
    for path in (bot, xp):
        try:
            py_compile.compile(path, doraise=True)
        except py_compile.PyCompileError as e:
            sys.exit(f"ERROR: {os.path.basename(path)} didn't compile.\n{e}")

    print(f"\nDone. Backups saved with timestamp {stamp}.")
    print("Both files compile cleanly.")


if __name__ == "__main__":
    main()
