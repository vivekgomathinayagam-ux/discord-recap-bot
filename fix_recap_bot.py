"""
fix_recap_bot.py  —  one-time repair script for the Bird Gang recap bot.

WHAT IT CHANGES
  1. bot.py ................ reads 5 days of history instead of 24 hours, so a
                             position opened earlier still has an entry price.
  2. bot.py (prompt) ....... adds two rules: only report today's activity, and
                             never print a percentage when the entry isn't visible.
  3. channels_config.json .. XImEs switches from "skip losers" to BALANCED
                             HIGHLIGHT MODE: every contract is tracked the same
                             way as every other analyst, every winner is shown,
                             the 2 biggest losses are shown, and one scoreboard
                             line closes the section.

HOW TO RUN
  Put this file in the bird-gang-recap-bot folder, then in Terminal:

      python3 fix_recap_bot.py

  It backs up both files first and refuses to change anything if it doesn't
  find what it expects. Safe to run more than once.
"""

import json
import os
import re
import shutil
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
BOT = os.path.join(HERE, "bot.py")
CFG = os.path.join(HERE, "channels_config.json")
STAMP = datetime.now().strftime("%Y%m%d_%H%M%S")

# How many hours of history to read. 120 = 5 days. Lower this to 72 (3 days)
# if the API cost per recap is too high.
LOOKBACK_HOURS = 120

SIG_RE = re.compile(
    r"async def fetch_channel_messages\(channel_id: int, hours: int = (\d+)\) -> list\[dict\]:"
)
NEW_SIG = (
    f"async def fetch_channel_messages(channel_id: int, hours: int = {LOOKBACK_HOURS})"
    " -> list[dict]:"
)

PROMPT_ANCHOR = "OUTPUT ONE LINE PER BRACKET showing only the final net number:"
PROMPT_MARKER = "THE TRANSCRIPT SPANS SEVERAL DAYS"

PROMPT_ADDITION = """THE TRANSCRIPT SPANS SEVERAL DAYS — OLDER MESSAGES ARE THERE FOR COST BASIS ONLY:
The transcript below may contain messages from the past several days, not only today. This is deliberate. A position closed today was often opened days earlier, and that earlier OPEN is the only place its entry price exists.
- Report ONLY activity dated today. A position that both opened and closed on an earlier day is NOT part of today's recap.
- Use earlier messages solely to find the OPEN and ADD fills of positions that were closed today, so you can compute a correct cost basis.
- "Today" is the recap date given at the top of the transcript, not the date of the last message you read.

NEVER PRINT A PERCENTAGE YOU CANNOT DERIVE — THIS OUTRANKS EVERY OTHER RULE:
A percentage requires the entry fill to be visible in the transcript. If a CLOSE appears today and no OPEN for that exact contract appears anywhere above it, you do not know the cost basis and you must not estimate one.
- Write it as: $TICKER STRIKE EXP — closed @ $X (entry not posted — % unavailable)
- Never work backwards from the exit price, and never borrow an entry from a similar contract or from a different expiry of the same strike. A 763P expiring 9/18 is not the same position as a 763P expiring 9/11.
- This rule applies to every analyst and every reporting mode, including any highlight mode.

TRACK EVERY POSITION THE SAME WAY FOR EVERY ANALYST — FILTER ONLY AT DISPLAY TIME:
An analyst's reporting mode controls what gets PRINTED, never what gets COMPUTED. Bracket and compute the net result for every contract every analyst traded today, using identical rules, before deciding which ones appear in the recap. Never skip the math on a position because you expect it to be a loser or because you expect it not to make the cut — that is how winners and losses both go missing.

"""

XIMES_MAIN_RULES = (
    "BALANCED HIGHLIGHT MODE (admin-approved exception for XImEs only — do not "
    "extend this to any other analyst). XImEs trades very high volume with many "
    "small scalps, so this section is weighted toward the wins — but it must never "
    "hide that losses happened.\n\n"
    "TRACKING IS IDENTICAL TO EVERY OTHER ANALYST. ONLY THE DISPLAY IS FILTERED. "
    "Merge this channel with the raw alerts feed and any screenshots, bracket every "
    "contract by ticker + strike + type + expiry, and compute the size-weighted net "
    "percentage for EVERY bracket before deciding what to show. Never skip the math "
    "on a contract because you expect it to be a loser.\n\n"
    "WHAT TO PRINT, in this order:\n"
    "1. Every position that closed GREEN today, best first. Never omit a winner. If "
    "there are more than 6 greens, print the top 6 and then a line '+N more green'.\n"
    "2. The 2 largest LOSSES of the day by percentage, marked with the correct emoji. "
    "If more than 2 positions closed red, add '+N more red' underneath. A day that had "
    "any red closes must never display zero of them.\n"
    "3. One final scoreboard line: 'Day: X closes — Y green, Z red - N expired, no exit "
    "posted.'\n\n"
    "The section should read like a highlight reel with an honest scoreboard under it. "
    "No per-trade narrative, no running dollar tally, and never a line claiming no other "
    "fills were found."
)

XIMES_RAW_RULES = (
    "BALANCED HIGHLIGHT MODE (see the main XImEs channel's rules). This is the PRIMARY "
    "source of individual fills (opens, adds, trims, closes) for XImEs. Merge into the "
    "main XImEs section rather than listing separately. Reconstruct every contract's "
    "full bracket from these fills and compute each one's net percentage — all of them, "
    "not only the ones you expect to be highlights. The main XImEs rules decide which of "
    "those results get printed."
)


def die(msg):
    print(f"\nSTOPPED: {msg}")
    print("Nothing was changed.")
    sys.exit(1)


def main():
    for path in (BOT, CFG):
        if not os.path.exists(path):
            die(f"can't find {os.path.basename(path)} in this folder.")

    bot_src = open(BOT, encoding="utf-8").read()
    cfg = json.load(open(CFG, encoding="utf-8"))

    if not SIG_RE.search(bot_src):
        die("couldn't find the fetch_channel_messages line in bot.py. It may have been edited already.")
    if PROMPT_ANCHOR not in bot_src:
        die("couldn't find the spot in the prompt where the new rules go.")

    channels = cfg.get("channels", {})
    ximes = [k for k, v in channels.items() if v.get("name", "").startswith("XImEs")]
    if not ximes:
        die("couldn't find an XImEs entry in channels_config.json.")

    shutil.copy2(BOT, f"{BOT}.{STAMP}.bak")
    shutil.copy2(CFG, f"{CFG}.{STAMP}.bak")
    print(f"Backed up bot.py and channels_config.json (suffix .{STAMP}.bak)")

    # --- bot.py: lookback ---------------------------------------------------
    old_hours = SIG_RE.search(bot_src).group(1)
    if old_hours == str(LOOKBACK_HOURS):
        print(f"bot.py  - lookback already {LOOKBACK_HOURS} hours, left alone")
    else:
        bot_src = SIG_RE.sub(NEW_SIG, bot_src, count=1)
        print(f"bot.py  - lookback changed from {old_hours} hours to {LOOKBACK_HOURS} "
              f"({LOOKBACK_HOURS // 24} days)")

    # --- bot.py: prompt rules ----------------------------------------------
    if PROMPT_MARKER in bot_src:
        print("bot.py  - prompt rules already present, left alone")
    else:
        bot_src = bot_src.replace(PROMPT_ANCHOR, PROMPT_ADDITION + PROMPT_ANCHOR, 1)
        print("bot.py  - added 3 new rules to the recap prompt")

    open(BOT, "w", encoding="utf-8").write(bot_src)

    # --- channels_config.json: XImEs ---------------------------------------
    for key in ximes:
        name = channels[key].get("name", "")
        channels[key]["rules"] = XIMES_RAW_RULES if "Raw" in name else XIMES_MAIN_RULES
        print(f"channels_config.json - rewrote rules for {name}")

    json.dump(cfg, open(CFG, "w", encoding="utf-8"), indent=2, ensure_ascii=False)

    print("\nDone. Restart the bot, then run  !bgrecap  in a test channel.")
    print(f"To undo: cp bot.py.{STAMP}.bak bot.py && cp channels_config.json.{STAMP}.bak channels_config.json")


if __name__ == "__main__":
    main()
