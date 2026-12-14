"""
remove_maz_line.py  —  takes the maz (ceo) line back out of the recap.

WHAT IT DOES
  Deletes the "STANDING LAST LINE" rule from the recap prompt in bot.py.
  Nothing else changes.

HOW TO RUN
  Put this file in the bird-gang-recap-bot folder, then in Terminal:

      python3 remove_maz_line.py

  Backs up bot.py first. Safe to run more than once.
"""

import ast
import os
import shutil
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
BOT = os.path.join(HERE, "bot.py")
STAMP = datetime.now().strftime("%Y%m%d_%H%M%S")

START = "STANDING LAST LINE"
END = "End with: NFA"


def die(msg):
    print(f"\nSTOPPED: {msg}")
    print("Nothing was changed.")
    sys.exit(1)


def main():
    if not os.path.exists(BOT):
        die("can't find bot.py in this folder.")

    src = open(BOT, encoding="utf-8").read()

    if START not in src:
        print("The maz line isn't in bot.py. Nothing to do.")
        return

    i = src.index(START)
    j = src.find(END, i)
    if j == -1:
        die("found the maz rule but not the end of it. Tell Claude before editing by hand.")

    new = src[:i] + src[j:]

    try:
        ast.parse(new)
    except SyntaxError as e:
        die(f"the edited file would not be valid Python (line {e.lineno}: {e.msg}).")

    shutil.copy2(BOT, f"{BOT}.{STAMP}.bak")
    open(BOT, "w", encoding="utf-8").write(new)
    print(f"Backed up bot.py (bot.py.{STAMP}.bak)")
    print(f"bot.py - removed the maz line rule ({j - i} characters)")
    print("\nDone. Commit and push. The next recap won't include it.")
    print(f"To undo: cp bot.py.{STAMP}.bak bot.py")


if __name__ == "__main__":
    main()
