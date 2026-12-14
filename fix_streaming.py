"""
fix_streaming.py  —  fixes "Streaming is required for operations that may take
longer than 10 minutes."

WHAT WENT WRONG
  Raising max_tokens to 32000 made the SDK estimate the request could run past
  10 minutes. It refuses to send a request that long without streaming.

WHAT THIS CHANGES  (2 edits to bot.py)
  1. Adds a small helper, _create_message(), that sends the request with
     streaming turned on and waits for the complete reply.
  2. Points all three Claude calls in generate_recap() at that helper instead
     of calling .create() directly.

  The helper returns exactly the same object .create() returned, so the rest
  of the code -- response.content, response.stop_reason, the retries -- is
  untouched. x_poster.py is not modified.

HOW TO RUN
  Put this file in the bird-gang-recap-bot folder, then in Terminal:

      python3 fix_streaming.py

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

ANCHOR = "def generate_recap(channel_data: dict, date_str: str, today=None) -> str:"
MARKER = "def _create_message("

HELPER = '''def _create_message(**kwargs):
    """
    Send a request to Claude with streaming enabled.

    The SDK refuses a normal (non-streaming) request when max_tokens is large
    enough that the call could run past 10 minutes -- that is what produced
    "Streaming is required for operations that may take longer than 10
    minutes" and killed the 9/15 recap. Streaming lifts that limit.

    get_final_message() waits for the whole reply and returns the same Message
    object .create() used to return, so every caller below stays unchanged --
    response.content, response.stop_reason and the existing retries all still
    work exactly as before.
    """
    with claude_client.messages.stream(**kwargs) as stream:
        return stream.get_final_message()


'''


def die(msg):
    print(f"\nSTOPPED: {msg}")
    print("Nothing was changed.")
    sys.exit(1)


def main():
    if not os.path.exists(BOT):
        die("can't find bot.py in this folder.")

    src = open(BOT, encoding="utf-8").read()
    original = src

    if ANCHOR not in src:
        die("couldn't find the generate_recap function in bot.py.")

    n_calls = src.count("claude_client.messages.create(")

    if MARKER in src and n_calls == 0:
        print("This fix has already been applied. Nothing to do.")
        return

    shutil.copy2(BOT, f"{BOT}.{STAMP}.bak")
    print(f"Backed up bot.py (bot.py.{STAMP}.bak)")

    if MARKER not in src:
        src = src.replace(ANCHOR, HELPER + ANCHOR, 1)
        print("bot.py - added the _create_message() streaming helper")
    else:
        print("bot.py - streaming helper already present, left alone")

    if n_calls:
        src = src.replace("claude_client.messages.create(", "_create_message(")
        print(f"bot.py - switched {n_calls} Claude call(s) to streaming")
    else:
        print("bot.py - Claude calls already switched, left alone")

    # Refuse to save a file that isn't valid Python.
    try:
        ast.parse(src)
    except SyntaxError as e:
        die(f"the edited file would not be valid Python (line {e.lineno}: {e.msg}).")

    if src == original:
        print("\nNothing needed changing.")
        return

    open(BOT, "w", encoding="utf-8").write(src)
    print("\nDone. Commit and push, then test with !bgrecap.")
    print(f"To undo: cp bot.py.{STAMP}.bak bot.py")


if __name__ == "__main__":
    main()
