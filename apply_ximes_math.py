"""
apply_ximes_math.py — makes XImEs' numbers come from code, not from the model.

Run once, from your bot folder:

    python3 apply_ximes_math.py

REQUIRES fills.py to be in the same folder first.

What changes: before the recap is written, the bot parses today's raw
XImEs alerts, computes every position bracket in Python, and hands Claude
a finished, ranked table. Claude formats it. It no longer does the math,
so the same day always produces the same numbers.

Each position gets two figures:
  net       - size-weighted across every fill, what following the alerts made
  best fill - cheapest entry to richest exit, computed for winners only

Nothing changes for any other analyst.

Makes a timestamped backup first. If an edit does not match exactly once,
it stops and changes NOTHING.
"""

import os
import shutil
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(HERE, "bot.py")

HELPER = """def _fmt_contract(raw):
    parts = raw.split()
    if len(parts) == 3 and "/" in parts[2]:
        mm, dd, _yy = parts[2].split("/")
        return "$%s %s %d/%d" % (parts[0], parts[1], int(mm), int(dd))
    return "$" + raw


def build_ximes_fill_table(channel_data):
    \"\"\"
    Compute XImEs' position math in Python from the raw alert feed.

    The raw feed is machine readable (OPEN/ADD/TRIM/CLOSE, qty, contract,
    price), so there is no reason to let a language model do this
    arithmetic. It computes here, once, the same way every time. The model
    receives finished numbers and only formats them.

    Returns "" for any other analyst -- XImEs is the only channel posting
    structured fills.
    \"\"\"
    try:
        from fills import parse_brackets
    except ImportError:
        print("[WARNING] fills.py not found — XImEs math falls back to the model.")
        return ""

    raw = channel_data.get("XImEs Raw")
    if not raw:
        return ""

    lines = [m for m in raw.get("messages", []) if "[TODAY]" in m]
    if not lines:
        return ""

    try:
        brackets = parse_brackets("\\n".join(lines))
    except Exception as exc:
        print("[WARNING] could not parse XImEs fills: %s" % exc)
        return ""

    scored = [b for b in brackets if b["status"] in ("closed", "unreconciled")
              and b.get("net") is not None]
    greens = sorted([b for b in scored if b["net"] > 0],
                    key=lambda b: b["best_fill"] if b["best_fill"] else b["net"],
                    reverse=True)
    reds = sorted([b for b in scored if b["net"] <= 0], key=lambda b: b["net"])
    still_open = [b for b in brackets if b["status"] == "open"]
    carried = [b for b in brackets if b["status"] == "exit_only"]

    if not scored:
        return ""

    def row(b):
        headline = b["best_fill"] if b["best_fill"] else b["net"]
        txt = "%s — %+.0f%%" % (_fmt_contract(b["contract"]), headline)
        if b["best_fill"] and abs(b["best_fill"] - b["net"]) >= 1:
            txt += " best fill (%+.0f%% net)" % b["net"]
        txt += "  [%d contract%s" % (b["entry_qty"], "" if b["entry_qty"] == 1 else "s")
        if b.get("realized") is not None:
            txt += ", {:+,.0f}".format(b["realized"]).replace("+", "+$").replace("-", "-$")
        txt += "]"
        if b["status"] == "unreconciled":
            txt += "  <ALERT FEED DOES NOT BALANCE: %d in / %d out — treat as approximate>" % (
                b["entry_qty"], b["exit_qty"])
        return txt

    out = ["", "=" * 62,
           "COMPUTED FILL MATH — XImEs — AUTHORITATIVE, DO NOT RECALCULATE",
           "=" * 62,
           "These percentages were calculated in code from today's raw alert",
           "feed. They are final. Use them EXACTLY as written for the XImEs",
           "section. Do NOT recompute, re-average, round differently, or",
           "replace any number with one read from a screenshot or a chat",
           "message. If a screenshot disagrees with a number below, the",
           "number below wins.",
           "",
           "Two figures per position:",
           "  net       = size-weighted result across every fill",
           "  best fill = cheapest entry to richest exit, winners only",
           "Print both when they differ, using the exact wording shown.",
           "Print one percentage when only one is given.",
           "",
           "GREEN CLOSES, already ranked — keep this order:"]

    if greens:
        for i, b in enumerate(greens, 1):
            out.append("  %d. %s" % (i, row(b)))
    else:
        out.append("  (none)")

    out.append("")
    out.append("RED CLOSES, largest loss first:")
    if reds:
        for i, b in enumerate(reds, 1):
            out.append("  %d. %s" % (i, row(b)))
    else:
        out.append("  (none)")

    if still_open:
        out.append("")
        out.append("NO EXIT POSTED (expired or still held):")
        for b in still_open:
            out.append("  - %s  [%d contract%s, avg $%.2f]" % (
                _fmt_contract(b["contract"]), b["entry_qty"], "" if b["entry_qty"] == 1 else "s", b["basis"]))

    if carried:
        out.append("")
        out.append("CLOSED TODAY BUT OPENED ON AN EARLIER DAY — no cost basis in")
        out.append("today's feed, so NO percentage exists. Never invent one:")
        for b in carried:
            out.append("  - %s" % _fmt_contract(b["contract"]))

    out.append("")
    out.append("SCOREBOARD LINE — print this verbatim:")
    out.append("  Day: %d closes — %d green, %d red, %d expired no exit posted." % (
        len(scored), len(greens), len(reds), len(still_open)))
    out.append("")
    out.append("Never use the phrase 'highlight reel' or describe the section as one.")
    out.append("=" * 62)
    out.append("")
    return "\\n".join(out)


"""

ANCHOR_FN = "def generate_recap(channel_data: dict, date_str: str, today=None) -> str:"

ANCHOR_INJECT = """    # Collect every image across all analysts, capped so one screenshot-heavy
    # day can't blow up cost or hit the API's per-request image limit."""

INJECT = """    # XImEs posts machine-readable fills, so the arithmetic happens here in
    # Python and Claude only formats the result. Any other analyst is
    # unaffected and still summarized from their messages.
    fill_table = build_ximes_fill_table(channel_data)
    if fill_table:
        raw_data += fill_table
        print("[INFO] XImEs fill math computed in code.")

"""


def main():
    if not os.path.exists(TARGET):
        sys.exit("ERROR: no bot.py in this folder. Run this from your bot folder.")
    if not os.path.exists(os.path.join(HERE, "fills.py")):
        sys.exit("ERROR: fills.py must be in this folder first. Download it, then re-run.")

    src = open(TARGET, "r", encoding="utf-8").read()

    if "build_ximes_fill_table" in src:
        sys.exit("Nothing to do -- bot.py already has this.")

    if "[TODAY]" not in src:
        sys.exit("STOPPED -- run apply_date_fix.py first. This builds on it.")

    for label, anchor in (("helper", ANCHOR_FN), ("injection point", ANCHOR_INJECT)):
        n = src.count(anchor)
        if n != 1:
            sys.exit("STOPPED -- found %d matches for the %s, expected 1. "
                     "Nothing changed." % (n, label))

    backup = os.path.join(HERE, "bot_backup_%s.py" % datetime.now().strftime("%Y%m%d_%H%M%S"))
    shutil.copy2(TARGET, backup)

    src = src.replace(ANCHOR_FN, HELPER + ANCHOR_FN, 1)
    src = src.replace(ANCHOR_INJECT, INJECT + ANCHOR_INJECT, 1)

    with open(TARGET, "w", encoding="utf-8") as f:
        f.write(src)

    print("Backup saved: %s" % os.path.basename(backup))
    print("bot.py updated.\n")
    print("Next:")
    print("  python3 -c \"import ast;ast.parse(open('bot.py').read());print('bot.py is valid')\"")


main()
