"""
apply_expiry_patch.py — makes expired contracts count as losses.

Two fixes:
  1. bot.py  — the recap prompt currently files "expired, no exit posted"
               as a neutral state. It becomes an explicit -100% red.
  2. x_poster.py — the card extractor currently drops any line without a
               number, so those losses never reached the card or the W/R
               footer. It now picks them up.

Run it once:   python3 apply_expiry_patch.py

Backs up both files. If anything doesn't match, nothing changes.
"""

import os
import shutil
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))

# ─────────────────────────── bot.py ───────────────────────────

BOT_OLD_1 = """- If a bracket was opened but no exit was ever posted, apply that analyst's RULES (day-trade-only analysts are closed at EOD; swing traders carry it as open)."""

BOT_NEW_1 = """- If a bracket was opened but no exit was ever posted, apply that analyst's RULES (day-trade-only analysts are closed at EOD; swing traders carry it as open).
- EXPIRED CONTRACTS ARE LOSSES. If a bracket was opened, the contract's expiry date is on or before the date of this recap, and no exit or trim was ever posted, then that contract expired worthless. Report it as a red at -100%, written as "-100% (expired, no exit posted)". This is arithmetic, not a guess: an option past its expiry with no exit is worth zero. Do NOT file it under a neutral "no result posted" state. Doing so silently inflates the day's record, which is worse than reporting the loss.
- The one exception: if the recap data contains an actual settlement value, a broker screenshot, or an explicit statement that the contract finished in the money, use that instead of -100%.
- ALERT BOTS ARE SCORED ON POSTED LEVELS, NOT FILLS. Some sources are alert bots rather than people trading their own money: they publish a suggested entry, targets and a stop, and never post a personal fill. For these sources compute net % from the posted levels: (exit level - entry level) / entry level * 100.
- The exit level is whichever actually happened: the posted close, the target that was hit, or the STOP that was hit. If a stop was hit, the result is the STOP PRICE, even when the contract traded far higher beforehand. A contract that runs up and then stops out is a loss at the stop, NOT a win at the high. Scoring the peak instead of the stop is one of the worst errors this recap can make, because it reports a trade nobody could have captured."""

BOT_OLD_2 = """Never guess and never imply a loss you cannot support. If the fills are too incomplete to compute a net percentage, write the honest state instead: "closed green"/"closed red" if direction is clear, "closed EOD (no exit posted)" for day-trade-only bots, or 👀 if no position was ever taken. An honest "no result posted" is always better than a fabricated number or an unearned 🔴."""

BOT_NEW_2 = """Never guess and never imply a loss you cannot support. If the fills are too incomplete to compute a net percentage, write the honest state instead: "closed green"/"closed red" if direction is clear, or 👀 if no position was ever taken. An honest "no result posted" is always better than a fabricated number or an unearned 🔴.

THIS RULE DOES NOT COVER EXPIRED CONTRACTS. A contract whose expiry has passed with no exit posted is a KNOWN -100%, not an unknown. Report it as a red per the EXPIRED CONTRACTS rule above. "closed EOD (no exit posted)" may ONLY be used for a contract whose expiry has not yet arrived. Treating an expired contract as unresolved is the same error as fabricating a win: it reports a better day than actually happened."""

# ──────────────────────── x_poster.py ─────────────────────────

XP_OLD = """- Ignore any line like "closed green" that has no specific number."""

XP_NEW = """- Ignore any line like "closed green" that has no specific number.
- A line marked expired with no exit posted IS a closed trade at -100. Include
  it with "pct": -100. These are real losses and must appear in the tally."""


def patch(path, edits, label):
    if not os.path.exists(path):
        return f"MISSING: {os.path.basename(path)}"
    src = open(path, encoding="utf-8").read()
    for name, old, _ in edits:
        n = src.count(old)
        if n != 1:
            return f"{label}: [{name}] found {n} matches, expected 1"
    return None


def main():
    bot = os.path.join(HERE, "bot.py")
    xp = os.path.join(HERE, "x_poster.py")

    bot_edits = [("expiry rule", BOT_OLD_1, BOT_NEW_1),
                 ("cannot-determine carve-out", BOT_OLD_2, BOT_NEW_2)]
    xp_edits = [("include expired trades", XP_OLD, XP_NEW)]

    problems = [p for p in (patch(bot, bot_edits, "bot.py"),
                            patch(xp, xp_edits, "x_poster.py")) if p]

    if problems:
        print("STOPPED — files don't look the way I expected.")
        print("Nothing was changed. Details:\n")
        print("\n".join("  " + p for p in problems))
        print("\nSend this output back and I'll adjust.")
        sys.exit(1)

    stamp = f"{datetime.now():%Y%m%d_%H%M%S}"
    for path, edits in ((bot, bot_edits), (xp, xp_edits)):
        shutil.copy2(path, os.path.join(HERE, f"{os.path.basename(path)[:-3]}_backup_{stamp}.py"))
        src = open(path, encoding="utf-8").read()
        for name, old, new in edits:
            src = src.replace(old, new, 1)
            print(f"  applied: {os.path.basename(path)} — {name}")
        open(path, "w", encoding="utf-8").write(src)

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
