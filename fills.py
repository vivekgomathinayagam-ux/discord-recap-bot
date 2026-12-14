"""
fills.py — turns raw alert lines into position brackets with real math.

No language model. Regex plus arithmetic, so the numbers are the same
every time you run it.

Standalone use:

    python3 fills.py dump_2026-09-17.txt

Later, bot.py will import parse_brackets() from this file.

Alert format it reads:
    OPEN 1 NDXP 29460C 09/17/26 @ $9.15 (Total: 1)
    ADD  2 NDXP 29460C 09/17/26 @ $7.26 (Total: 4)
    TRIM 1 NDXP 29460C 09/17/26 @ $11.10 (Total: 3)
    CLOSE 1 NDXP 29460C 09/17/26 @ $19.10

Two numbers per bracket:
    net       - size-weighted: blended exit / blended basis - 1.
                What someone following the alerts actually made.
    best_fill - cheapest entry to richest exit in the same bracket.
                Only computed when net is positive, so a losing trade
                can never produce a green headline number.
"""

import re
import sys

FILL_RE = re.compile(
    r"(OPEN|ADD|TRIM|CLOSE)\s+(\d+)\s+"
    r"([A-Z]+)\s+([\d.]+)([CP])\s+(\d{2}/\d{2}/\d{2})\s+"
    r"@\s+\$([\d.]+)"
    r"(?:\s+\(Total:\s*(\d+)\))?"
)
TIME_RE = re.compile(r"^\[(.+?)\]")

ENTRY_ACTIONS = ("OPEN", "ADD")


def parse_fills(text):
    """Every alert line, in order, as dicts."""
    fills = []
    stamp = None
    for line in text.splitlines():
        t = TIME_RE.match(line)
        if t:
            stamp = t.group(1)
        m = FILL_RE.search(line)
        if not m:
            continue
        action, qty, ticker, strike, cp, expiry, price, total = m.groups()
        fills.append({
            "time": stamp,
            "action": action,
            "qty": int(qty),
            "contract": "%s %s%s %s" % (ticker, strike, cp, expiry),
            "price": float(price),
            "total": int(total) if total else None,
        })
    return fills


def parse_brackets(text):
    """
    Group fills into round trips. A bracket ends when the position goes
    flat; the next fill on that contract starts a new one.
    """
    brackets = []
    live = {}

    for f in parse_fills(text):
        key = f["contract"]
        b = live.get(key)
        if b is None:
            b = {
                "contract": key, "entries": [], "exits": [],
                "qty": 0, "opened": f["time"], "closed_at": None,
                "over_closed": False,
            }
            live[key] = b
            brackets.append(b)

        if f["action"] in ENTRY_ACTIONS:
            b["entries"].append((f["qty"], f["price"], f["time"]))
            b["qty"] += f["qty"]
        else:
            b["exits"].append((f["qty"], f["price"], f["time"]))
            b["qty"] -= f["qty"]
            if b["qty"] < 0:
                b["over_closed"] = True
            if b["qty"] <= 0:
                b["closed_at"] = f["time"]
                del live[key]

    for b in brackets:
        _score(b)
    return brackets


def _score(b):
    ent_qty = sum(q for q, _, _ in b["entries"])
    exit_qty = sum(q for q, _, _ in b["exits"])
    b["entry_qty"] = ent_qty
    b["exit_qty"] = exit_qty
    b["net"] = None
    b["best_fill"] = None
    b["realized"] = None

    if not b["entries"]:
        b["status"] = "exit_only"      # opened on an earlier day
        return
    if not b["exits"]:
        b["status"] = "open"           # no exit posted
        b["basis"] = sum(q * p for q, p, _ in b["entries"]) / ent_qty
        return

    b["basis"] = sum(q * p for q, p, _ in b["entries"]) / ent_qty
    b["blended_exit"] = sum(q * p for q, p, _ in b["exits"]) / exit_qty
    b["net"] = (b["blended_exit"] / b["basis"] - 1) * 100
    b["realized"] = (
        sum(q * p for q, p, _ in b["exits"]) - sum(q * p for q, p, _ in b["entries"])
    ) * 100

    # Cheapest entry to richest exit. Only on a genuine winner -- a losing
    # bracket must never surface a positive headline number.
    if b["net"] > 0:
        lo = min(p for _, p, _ in b["entries"])
        hi = max(p for _, p, _ in b["exits"])
        if hi > lo:
            b["best_fill"] = (hi / lo - 1) * 100

    if b["over_closed"] or ent_qty != exit_qty:
        b["status"] = "unreconciled"   # alert feed doesn't balance
    else:
        b["status"] = "closed"


def best_of_day(brackets):
    """The highest net among cleanly closed, profitable brackets."""
    ok = [b for b in brackets if b["status"] == "closed" and b["net"] and b["net"] > 0]
    return max(ok, key=lambda b: b["net"]) if ok else None


def main():
    if len(sys.argv) < 2:
        sys.exit("usage: python3 fills.py dump_YYYY-MM-DD.txt")
    text = open(sys.argv[1], "r", encoding="utf-8").read()
    brackets = parse_brackets(text)

    print("%-22s %8s %8s %9s %10s  %s" % (
        "CONTRACT", "BASIS", "EXIT", "NET", "BEST FILL", "STATUS"))
    print("-" * 84)
    for b in brackets:
        if b["status"] in ("exit_only", "open"):
            print("%-22s %8s %8s %9s %10s  %s" % (
                b["contract"], "-", "-", "-", "-", b["status"]))
            continue
        bf = "%+.2f%%" % b["best_fill"] if b["best_fill"] else "-"
        note = b["status"] if b["status"] != "closed" else ""
        if b["status"] == "unreconciled":
            note += " (%d in / %d out)" % (b["entry_qty"], b["exit_qty"])
        print("%-22s %8.4f %8.4f %+8.2f%% %10s  %s" % (
            b["contract"], b["basis"], b["blended_exit"], b["net"], bf, note))

    best = best_of_day(brackets)
    print("")
    if best:
        line = "BEST TRADE: %s  net %+.2f%%" % (best["contract"], best["net"])
        if best["best_fill"]:
            line += "  |  best fill +%.2f%%" % best["best_fill"]
        print(line)
    else:
        print("BEST TRADE: none closed green today.")


if __name__ == "__main__":
    main()
