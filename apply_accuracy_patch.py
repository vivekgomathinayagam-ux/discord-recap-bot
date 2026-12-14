"""
apply_accuracy_patch.py — fixes the four issues from the Oct 12 accuracy check.

1. PAIRED ALERTS SPLIT IN TWO
   Neo posts "SPX 7805C @ $4.35 · SPY 778C @ $0.40" as one alert. The recap
   counted it as two trades and inflated the day's count.

2. A FABRICATED -100%
   My own expiry rule said "expired with no exit = -100%". That is sound
   arithmetic WHEN an entry price is on record. The SPY 779C had none —
   just "779 spy call 0dte" with no price, no size, no exit. The bot knew
   it was a loss and printed a number that exists nowhere. It now reports
   the honest form and still counts it red.

3. "STILL OPEN - none" WHEN IT MEANT "NOTHING VISIBLE"
   AB posted nothing on Oct 12 but holds IBM, IWM, INTC, HOOD and more.
   The bot read silence as a flat book. It also cannot see positions
   opened before the lookback window, so a bare "none" claims a
   completeness it does not have.

4. TALLY DOUBLE-COUNT
   "0 green, 1 red - 1 expired" counted one trade in two buckets. Expired
   IS red; it is not a third category.

Also: every configured analyst now gets a line even when silent, so a
quiet analyst does not simply vanish from the recap.

Run it once:   python3 apply_accuracy_patch.py
Backs up first. If anything doesn't match, nothing changes.
"""

import os
import shutil
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))

# ══════════════════════════ bot.py ══════════════════════════

# --- 1 & 2: entry price required before any percentage -------------------

EXPIRY_OLD = ('Report it as a red at -100%, written as "-100% (expired, no exit posted)". '
              'This is arithmetic, not a guess: an option past its expiry with no exit is worth zero.')

EXPIRY_NEW = ('Report it as a red at -100%, written as "-100% (expired, no exit posted)" — but ONLY if an '
              'entry price is actually on record for it. This is arithmetic, not a guess: an option past '
              'its expiry with no exit is worth zero. If NO entry price was ever posted, you cannot state '
              'a percentage, because there is no number to compute one from. Write it as '
              '"$TICKER STRIKE EXPIRY — called, no entry or exit posted — counted red" and count it as a '
              'red in the tally. Stating "-100%" for a contract whose entry price appears nowhere is '
              'fabricating data, which is exactly as bad as hiding a loss.')

# --- paired alerts and third-party price prints ---------------------------

PAIRED_ANCHOR = ('Scoring the peak instead of the stop is one of the worst errors this recap can make, '
                 'because it reports a trade nobody could have captured.')

PAIRED_NEW = PAIRED_ANCHOR + '''
- ONE ALERT IS ONE ENTRY EVENT, EVEN WHEN IT NAMES SEVERAL CONTRACTS. A single message that posts more than one contract at once — "SPX 7805C @ $4.35 · SPY 778C @ $0.40" — is ONE alert with two legs, not two separate trades. Report it on one line showing both legs, and count it ONCE in that analyst's tally. Splitting a paired alert into two entries inflates the day's trade count.
- A BARE PRICE POSTED BY SOMEONE ELSE IS NOT A FILL. If a member or a different user posts a number ("4.70") in the channel, that is a price print or a comment, not an exit by the analyst. Only treat a message as an exit when the analyst or alert source themselves posts it as a close, trim or stop. A third party quoting a price does not close anyone's position.'''

# --- 3: STILL OPEN honesty ------------------------------------------------

OPEN_OLD = 'If nothing is open, write "📂 STILL OPEN — none".'

OPEN_NEW = '''If no open position appears anywhere in the transcript, write "📂 STILL OPEN — none visible in the lookback window". NEVER write a bare "none". The transcript only reaches back a few days, so a position opened before that window is invisible to you, and a flat "none" claims a completeness you do not have.

SILENCE IS NOT A FLAT BOOK. An analyst who posted nothing today has NOT closed anything. Do not infer that a quiet analyst holds no positions. If a swing analyst was silent today, say "no activity posted today — open positions not re-confirmed" rather than anything implying they are flat.'''

# --- 4: tally counts each position once -----------------------------------

TALLY_ANCHOR = "PER-ANALYST RULES:"

TALLY_NEW = '''COUNTING — EACH POSITION LANDS IN EXACTLY ONE BUCKET:
If you print a count of the day's results, every closed position is counted once and only once, as either a win or a loss. There is no third bucket.
- An expired contract is a LOSS. It is not "1 red + 1 expired" — that is the same trade counted twice. One expired contract with one losing close is 1 red total if they are the same position.
- A contract counted red with no percentage is still one red.
- A paired alert naming two contracts is ONE entry, counted once.
- Open positions are not counted as wins or losses at all; they belong only in the STILL OPEN line.
Before you print any count, add the buckets up and check the total equals the number of distinct closed positions you reported. If it does not, you have double-counted.

EVERY ANALYST GETS A LINE:
Every analyst present in the data gets a section, including one who posted nothing. A silent analyst is reported as "no activity posted today", never omitted. An analyst who silently disappears from the recap looks identical to an analyst who had a bad day, and over time that is its own way of hiding losses.

PER-ANALYST RULES:'''

BOT_EDITS = [
    ("no percentage without an entry price", EXPIRY_OLD, EXPIRY_NEW),
    ("paired alerts + third-party prices", PAIRED_ANCHOR, PAIRED_NEW),
    ("STILL OPEN never claims 'none'", OPEN_OLD, OPEN_NEW),
    ("tally counts each position once", TALLY_ANCHOR, TALLY_NEW),
]

# ══════════════════════ x_poster.py ══════════════════════

XP_OLD = """- Include losing trades and stopped-out trades. Do NOT return winners only.
  The card is meant to show the real day, big losses included."""

XP_NEW = """- Include losing trades and stopped-out trades. Do NOT return winners only.
  The card is meant to show the real day, big losses included.
- A trade that is a known loss but has NO computable percentage — called but
  never priced, or expired with no entry on record — is returned with
  "pct": null and "result": "red". Never invent a number for it. It will be
  counted in the win/loss tally without being drawn as a row.
- A single alert naming two contracts is ONE trade, not two."""

XP_EDITS = [("unpriced losses count without a number", XP_OLD, XP_NEW)]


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
    if "_is_win" not in open(cr, encoding="utf-8").read():
        sys.exit("ERROR: card_render.py is an older version.\n"
                 "       Replace it with the updated one, then rerun.")

    if "counted red" in open(bot, encoding="utf-8").read():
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
