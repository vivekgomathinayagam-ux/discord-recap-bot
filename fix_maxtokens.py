"""
fix_maxtokens.py  —  fixes "No text block found (stop_reason=max_tokens)".

WHAT WENT WRONG
  Claude's thinking used the whole 16000-token output budget and left nothing
  for the recap itself. Bigger transcript (5 days) + medium effort = long
  thinking. The response came back with a ThinkingBlock and no text.

WHAT THIS CHANGES  (4 edits to bot.py)
  1. max_tokens 16000 -> 32000, so thinking and the recap both have room.
  2. effort "medium" -> "low", so thinking stays short. The recap prompt is
     detailed enough that it does not need deep reasoning.
  3. lookback 120 hours -> 72 hours (3 days). Still covers every case that
     broke on 9/11, with roughly half the input.
  4. Adds an automatic retry: if thinking ever eats the budget again, the bot
     retries once with thinking switched off instead of failing the day.

HOW TO RUN
  Put this file in the bird-gang-recap-bot folder, then in Terminal:

      python3 fix_maxtokens.py

  Backs up bot.py first. Safe to run more than once.
"""

import os
import re
import shutil
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
BOT = os.path.join(HERE, "bot.py")
STAMP = datetime.now().strftime("%Y%m%d_%H%M%S")

NEW_MAX_TOKENS = 32000
NEW_EFFORT = "low"
NEW_LOOKBACK = 72

RETRY_MARKER = "Retrying with thinking disabled"

OLD_RAISE = '''        block_types = [type(b).__name__ for b in response.content]
        print(f"[DEBUG] stop_reason={response.stop_reason} block_types={block_types} usage={response.usage}")
        raise ValueError(f"No text block found (stop_reason={response.stop_reason}, blocks={block_types})")'''

NEW_RAISE = '''        block_types = [type(b).__name__ for b in response.content]
        print(f"[DEBUG] stop_reason={response.stop_reason} block_types={block_types} usage={response.usage}")

        # Thinking consumed the entire output budget and left no room for the
        # recap text. This is what killed the 9/15 recap. Rather than lose the
        # day, retry once with thinking switched off so every token goes to
        # the answer. A recap written without extended thinking is still a
        # recap; no recap at all is not.
        if response.stop_reason == "max_tokens":
            print("[WARN] Thinking consumed the output budget. Retrying with thinking disabled...")
            try:
                response = claude_client.messages.create(
                    model=CLAUDE_MODEL,
                    max_tokens=%d,
                    system=RECAP_SYSTEM_PROMPT,
                    messages=[{"role": "user", "content": user_content}]
                )
                for block in response.content:
                    if hasattr(block, "text"):
                        print("[INFO] No-thinking retry succeeded.")
                        return block.text
            except Exception:
                print("[ERROR] No-thinking retry also failed.")

        raise ValueError(f"No text block found (stop_reason={response.stop_reason}, blocks={block_types})")''' % NEW_MAX_TOKENS


def die(msg):
    print(f"\nSTOPPED: {msg}")
    print("Nothing was changed.")
    sys.exit(1)


def main():
    if not os.path.exists(BOT):
        die("can't find bot.py in this folder.")

    src = open(BOT, encoding="utf-8").read()
    original = src

    shutil.copy2(BOT, f"{BOT}.{STAMP}.bak")
    print(f"Backed up bot.py (bot.py.{STAMP}.bak)")

    # 1. max_tokens
    n = len(re.findall(r"max_tokens=16000,", src))
    if n:
        src = src.replace("max_tokens=16000,", f"max_tokens={NEW_MAX_TOKENS},")
        print(f"bot.py - max_tokens 16000 -> {NEW_MAX_TOKENS} ({n} place(s))")
    else:
        print("bot.py - max_tokens already changed, left alone")

    # 2. effort
    n = len(re.findall(r'"effort": "medium"', src))
    if n:
        src = src.replace('"effort": "medium"', f'"effort": "{NEW_EFFORT}"')
        print(f'bot.py - effort "medium" -> "{NEW_EFFORT}" ({n} place(s))')
    else:
        print("bot.py - effort already changed, left alone")

    # 3. lookback
    m = re.search(
        r"async def fetch_channel_messages\(channel_id: int, hours: int = (\d+)\)", src
    )
    if not m:
        die("couldn't find the fetch_channel_messages line in bot.py.")
    if m.group(1) == str(NEW_LOOKBACK):
        print(f"bot.py - lookback already {NEW_LOOKBACK} hours, left alone")
    else:
        src = src.replace(
            f"hours: int = {m.group(1)})", f"hours: int = {NEW_LOOKBACK})", 1
        )
        print(f"bot.py - lookback {m.group(1)} -> {NEW_LOOKBACK} hours (3 days)")

    # 4. retry on max_tokens
    if RETRY_MARKER in src:
        print("bot.py - max_tokens retry already present, left alone")
    elif OLD_RAISE in src:
        src = src.replace(OLD_RAISE, NEW_RAISE, 1)
        print("bot.py - added automatic retry with thinking disabled")
    else:
        print("bot.py - WARNING: couldn't find the error block to add the retry.")
        print("         The other 3 fixes still applied. Tell Claude this happened.")

    if src == original:
        print("\nNothing needed changing.")
        return

    open(BOT, "w", encoding="utf-8").write(src)
    print(f"\nDone. Commit and push, then run  !bgrecap  to test.")
    print(f"To undo: cp bot.py.{STAMP}.bak bot.py")


if __name__ == "__main__":
    main()
