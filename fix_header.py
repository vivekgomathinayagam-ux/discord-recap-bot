"""
fix_header.py  —  removes the "(highlight mode)" label from the XImEs header.

WHAT IT CHANGES
  1. channels_config.json .. tells XImEs's section to print a plain header,
                             identical in style to every other analyst.
  2. bot.py (prompt) ....... a general rule so no analyst's header ever gets a
                             mode label appended, on any future recap.

  No other behaviour changes. XImEs still reports the same way -- wins first,
  two biggest losses, scoreboard line. Only the header text changes.

HOW TO RUN
  Put this file in the bird-gang-recap-bot folder, then in Terminal:

      python3 fix_header.py

  Backs up both files first. Safe to run more than once.
"""

import json
import os
import shutil
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
BOT = os.path.join(HERE, "bot.py")
CFG = os.path.join(HERE, "channels_config.json")
STAMP = datetime.now().strftime("%Y%m%d_%H%M%S")

CFG_RULE = (
    " SECTION HEADER: print the header as just the emoji and the name — "
    "'XImEs' and nothing else. Never append '(highlight mode)', "
    "'(highlight reel)', '(highlights only)', or any other parenthetical or "
    "note about how this section is compiled. It must look identical in style "
    "to every other analyst's header."
)
CFG_MARKER = "SECTION HEADER: print the header as just the emoji"

PROMPT_ANCHOR = "OUTPUT FORMAT:"
PROMPT_MARKER = "NEVER NAME A REPORTING MODE IN THE OUTPUT"

PROMPT_RULE = """NEVER NAME A REPORTING MODE IN THE OUTPUT:
The rules you are given for each analyst are internal instructions, not content for the recap. Never print "highlight mode", "highlight reel", "highlight-only", "balanced mode", "day-trade only", or any similar label anywhere in the output, and never add a parenthetical after an analyst's name explaining how their section was compiled. Every analyst section header is the analyst's emoji followed by their name — nothing else — and every section must look the same in style as every other one.

"""


def die(msg):
    print(f"\nSTOPPED: {msg}")
    print("Nothing was changed.")
    sys.exit(1)


def main():
    for path in (BOT, CFG):
        if not os.path.exists(path):
            die(f"can't find {os.path.basename(path)} in this folder.")

    src = open(BOT, encoding="utf-8").read()
    cfg = json.load(open(CFG, encoding="utf-8"))
    channels = cfg.get("channels", {})

    ximes = [k for k, v in channels.items() if v.get("name", "").startswith("XImEs")]
    if not ximes:
        die("couldn't find an XImEs entry in channels_config.json.")
    if PROMPT_ANCHOR not in src:
        die("couldn't find the OUTPUT FORMAT section in the prompt.")

    shutil.copy2(BOT, f"{BOT}.{STAMP}.bak")
    shutil.copy2(CFG, f"{CFG}.{STAMP}.bak")
    print(f"Backed up bot.py and channels_config.json (suffix .{STAMP}.bak)")

    changed = 0
    for key in ximes:
        rules = channels[key].get("rules", "")
        if CFG_MARKER in rules:
            continue
        channels[key]["rules"] = rules.rstrip() + CFG_RULE
        changed += 1
        print(f"channels_config.json - plain header rule added for {channels[key]['name']}")
    if changed:
        json.dump(cfg, open(CFG, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    else:
        print("channels_config.json - header rule already present, left alone")

    if PROMPT_MARKER in src:
        print("bot.py - prompt rule already present, left alone")
    else:
        src = src.replace(PROMPT_ANCHOR, PROMPT_RULE + PROMPT_ANCHOR, 1)
        open(BOT, "w", encoding="utf-8").write(src)
        print("bot.py - added a general no-mode-labels rule to the prompt")

    print("\nDone. Commit and push, then test with !bgrecap.")
    print(f"To undo: cp bot.py.{STAMP}.bak bot.py && cp channels_config.json.{STAMP}.bak channels_config.json")


if __name__ == "__main__":
    main()
