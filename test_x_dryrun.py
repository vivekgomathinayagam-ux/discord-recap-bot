"""
test_x_dryrun.py — run the X posting logic on a real recap, without posting.

Put a recap in a plain text file in this folder, then run:

    python3 test_x_dryrun.py recap1.txt

With no file name, it looks for recap.txt, and if that's missing it falls
back to the built-in sample below.

Nothing is sent to X. Nothing is sent to Discord. It prints the post your
bot WOULD have made. Cost is one small Claude call, a fraction of a cent.
"""

import os
import sys
from datetime import datetime

# -- Force dry run BEFORE x_poster is imported ---------------------------
# x_poster reads its settings the moment it is imported, so these have to
# be set first. This makes dry run true no matter what your .env says.
os.environ["X_ENABLED"] = "true"
os.environ["X_DRY_RUN"] = "true"

from dotenv import load_dotenv

load_dotenv()  # does not overwrite the two values set above

import anthropic
import x_poster

# Throwaway state file, so testing can't make the real 4:30 run think it
# has already posted today.
x_poster.STATE_PATH = "/tmp/x_state_TEST.json"

HERE = os.path.dirname(os.path.abspath(__file__))

FALLBACK_RECAP = """**BIRD GANG DAILY RECAP**

**Closed Trades**
- $SPXW 7695P 8/19 - closed +140% (Analyst: Rico)
- $SPY 655C 8/19 - closed +38% (Analyst: Rico)

**Market Notes**
Choppy open, trend took hold after 11am.
"""


def load_recap():
    """Returns (recap_text, where_it_came_from)."""
    if len(sys.argv) > 1:
        name = sys.argv[1]
        path = os.path.join(HERE, name)
        if not os.path.exists(path):
            sys.exit("ERROR: no file called " + name + " in this folder.")
        return open(path, "r", encoding="utf-8").read(), name

    default = os.path.join(HERE, "recap.txt")
    if os.path.exists(default):
        return open(default, "r", encoding="utf-8").read(), "recap.txt"

    return FALLBACK_RECAP, "built-in sample"


def main():
    key = os.getenv("ANTHROPIC_API_KEY") or os.getenv("CLAUDE_API_KEY")
    if not key:
        raise SystemExit(
            "No Anthropic key found in .env. Check what the line is called in "
            "your .env file - it should be ANTHROPIC_API_KEY."
        )

    recap, source = load_recap()

    if not recap.strip():
        sys.exit("ERROR: " + source + " is empty.")

    model = os.getenv("CLAUDE_MODEL", "claude-sonnet-5")

    print("Recap from: " + source + "  (" + str(len(recap)) + " chars)")
    print("Model: " + model)
    print("Threshold: %.0f%%" % x_poster.X_MIN_TRADE_PCT)
    print("Dry run: %s  (must say True)" % x_poster.X_DRY_RUN)
    print("-" * 50)

    client = anthropic.Anthropic(api_key=key)
    x_poster.maybe_post_recap_to_x(client, model, recap, datetime.now())

    print("-" * 50)
    print("Done. Nothing was posted to X.")


main()
