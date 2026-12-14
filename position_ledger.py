"""
position_ledger.py - one result per POSITION, never per fill.

Replays XImEs' raw alert feed in order and tracks every position from its
first alert to its last, the way a broker statement would:

    OPEN 1 SPXW 7755C 10/21/26 @ $2.95 (Total: 1)
    ADD 2 SPY 777C 10/28/26 @ $3.78 (Total: 4)
    TRIM 2 SPXW 7765C 10/21/26 @ $1.85 (Total: 3)
    CLOSE 1 SPXW 7755C 10/21/26 @ $5.20

Rules (each one fixes a real error from the Oct 21 recap):

  * One result per position. No "best fill" numbers, ever.
  * If the feed starts mid-position (first alert is a TRIM, ADD or CLOSE),
    the size held before the feed is worked out from "Total:" and those
    contracts are marked as having an unknown entry.
  * Contracts still held after 4:00 PM ET on expiry day expire at $0.
  * Unknown entry + some contracts expired worthless = RED. The break-even
    entry is kept for reference.
  * Unknown entry with nothing expired = unresolved, unless the loss is
    certain no matter what the entry was.
  * Positions that have not expired and were not closed are "still open".
    They never count toward the day's closes.
  * A repeated CLOSE (same contract, size and price, after the position is
    already flat) is ignored.

Nothing in here calls a language model. Same input, same output, every time.
"""

import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
EXPIRY_CLOSE = time(16, 0)          # options stop trading 4:00 PM ET
DUPLICATE_WINDOW = timedelta(hours=24)

ALERT_RE = re.compile(
    r"\b(OPEN|ADD|TRIM|CLOSE)\s+(\d+)\s+\$?([A-Z]{1,6})\s+"
    r"(\d+(?:\.\d+)?)([CP])\s+(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?"
    r"\s*@\s*\$?(\d*\.\d+|\d+)"
    r"(?:\s*\(\s*Total:\s*(\d+)\s*\))?"
)

# "[Tue Oct 21 01:58 PM [TODAY]] [BOT] Name: ..." - the bot's transcript stamp
STAMP_RE = re.compile(r"^\[(\w{3} \w{3} \d{1,2} \d{1,2}:\d{2} [AP]M)")


# ─── Parsing ─────────────────────────────────────────────────────────────────

def _strike_str(s):
    v = float(s)
    return ("%d" % v) if v == int(v) else ("%g" % v)


def parse_alerts(text, when):
    """Every alert found in one message. `when` must be timezone-aware."""
    out = []
    for m in ALERT_RE.finditer(text or ""):
        action, qty, sym, strike, right, mm, dd, yy, price, total = m.groups()
        local = when.astimezone(ET)
        if yy:
            year = int(yy) + (2000 if len(yy) == 2 else 0)
        else:
            year = local.year
            if (int(mm), int(dd)) < (local.month, local.day) and local.month == 12:
                year += 1
        try:
            expiry = date(year, int(mm), int(dd))
        except ValueError:
            continue
        out.append({
            "when": local,
            "action": action,
            "qty": int(qty),
            "symbol": sym,
            "strike": _strike_str(strike),
            "right": right,
            "expiry": expiry,
            "price": float(price),
            "total": int(total) if total is not None else None,
        })
    return out


def events_from_messages(messages):
    """messages: iterable of (aware datetime, text) in channel order."""
    events = []
    for when, text in messages:
        events.extend(parse_alerts(text, when))
    return events


def events_from_transcript(lines, today, tz):
    """
    Fallback for the bot's formatted transcript lines, whose stamps have no
    year or timezone. `today` is the recap datetime, `tz` the bot's TIMEZONE.
    """
    events = []
    for line in lines:
        m = STAMP_RE.match(line)
        if not m:
            continue
        try:
            naive = datetime.strptime("%s %d" % (m.group(1), today.year),
                                      "%a %b %d %I:%M %p %Y")
        except ValueError:
            continue
        if naive.date() > today.date() + timedelta(days=1):
            naive = naive.replace(year=today.year - 1)
        events.extend(parse_alerts(line[m.end():], naive.replace(tzinfo=tz)))
    return events


# ─── Replay ──────────────────────────────────────────────────────────────────

class Position:
    def __init__(self, key, first_when):
        self.symbol, self.strike, self.right, self.expiry = key
        self.key = key
        self.opened_at = first_when
        self.held = 0
        self.known_qty = 0        # contracts bought inside the feed
        self.known_cost = 0.0     # their cost, per-contract price units
        self.unknown_qty = 0      # contracts held with no entry in the feed
        self.exit_qty = 0
        self.proceeds = 0.0
        self.expired_qty = 0
        self.missing_exit_qty = 0  # sold somewhere the feed never showed
        self.status = "open"       # open | closed | expired
        self.closed_at = None
        self.last_close = None     # (qty, price) of the final CLOSE alert
        self.notes = []

    # display
    @property
    def label(self):
        return "$%s %s%s %d/%d" % (self.symbol, self.strike, self.right,
                                   self.expiry.month, self.expiry.day)

    @property
    def short_label(self):
        return "%s %s%s %d/%d" % (self.symbol, self.strike, self.right,
                                  self.expiry.month, self.expiry.day)

    @property
    def total_in(self):
        return self.known_qty + self.unknown_qty

    def _reconcile(self, total):
        diff = total - self.held
        if diff > 0:
            self.unknown_qty += diff
            self.held += diff
            self.notes.append("%d contract(s) held before the feed showed them" % diff)
        elif diff < 0:
            self.missing_exit_qty += -diff
            self.held += diff
            self.notes.append("%d contract(s) sold without an alert" % -diff)

    def apply(self, ev):
        q, p = ev["qty"], ev["price"]
        if ev["action"] in ("OPEN", "ADD"):
            self.held += q
            self.known_qty += q
            self.known_cost += q * p
        else:
            self.held -= q
            self.exit_qty += q
            self.proceeds += q * p
            if self.held < 0:                 # feed started mid-position
                self.unknown_qty += -self.held
                self.held = 0
        if ev["total"] is not None:
            self._reconcile(ev["total"])
        if ev["action"] == "CLOSE":
            if self.held > 0:                 # CLOSE means flat
                self.notes.append("CLOSE alert covered %d fewer contract(s) than held; "
                                  "remainder counted at the close price" % self.held)
                self.exit_qty += self.held
                self.proceeds += self.held * p
                self.held = 0
            self.status = "closed"
            self.closed_at = ev["when"]
            self.last_close = (q, p)

    def expire(self, at):
        self.expired_qty += self.held
        self.held = 0
        self.status = "expired"
        self.closed_at = at

    # result
    def result(self):
        """
        kind:  green | red | flat | unresolved
        pct:   float or None
        text:  the recap line, ready to print
        """
        lbl = self.label
        cost = self.known_cost
        exp = self.expired_qty
        total = self.total_in

        if self.missing_exit_qty:
            if self.unknown_qty == 0 and cost and self.proceeds >= cost:
                return self._r("green", None, "🟢 %s — closed green (some exits not posted)" % lbl)
            return self._r("unresolved", None, "⚪ %s — some exits not posted, result unknown" % lbl)

        if self.unknown_qty == 0:
            if not cost:
                return self._r("unresolved", None, "⚪ %s — entry not in feed" % lbl)
            pct = (self.proceeds - cost) / cost * 100
            if exp and exp == total:
                return self._r("red", -100.0, "🔴 %s — -100%% (expired, no exit posted)" % lbl)
            if pct > 0:
                emoji = "💰" if pct >= 50 else "🟢"
                txt = "%s %s — %+.0f%%" % (emoji, lbl, pct)
                kind = "green"
            elif pct < 0:
                txt = "🔴 %s — %+.0f%%" % (lbl, pct)
                kind = "red"
            else:
                txt = "⚪ %s — 0%% (flat)" % lbl
                kind = "flat"
            if exp:
                txt += " (%d of %d contracts expired worthless)" % (exp, total)
            return self._r(kind, pct, txt)

        # Some contracts were bought before the feed started.
        be = (self.proceeds - cost) / self.unknown_qty
        if exp:
            return self._r("red", None,
                           "🔴 %s — RED — %d of %d contracts expired worthless" % (lbl, exp, total),
                           breakeven=be)
        if be <= 0:
            return self._r("red", None, "🔴 %s — RED (entry not in feed)" % lbl, breakeven=be)
        if self.known_qty == 0 and self.last_close and self.exit_qty == self.last_close[0]:
            return self._r("unresolved", None,
                           "⚪ %s — closed @ $%.2f (entry not in feed)" % (lbl, self.last_close[1]),
                           breakeven=be)
        return self._r("unresolved", None, "⚪ %s — entry not in feed" % lbl, breakeven=be)

    def _r(self, kind, pct, text, breakeven=None):
        return {"kind": kind, "pct": pct, "text": text, "breakeven": breakeven,
                "label": self.label, "contracts": self.total_in,
                "expired": self.expired_qty, "notes": list(self.notes)}


def _expiry_close(d):
    return datetime.combine(d, EXPIRY_CLOSE, tzinfo=ET)


def replay(events, as_of):
    """Replay alerts up to `as_of` (aware datetime). Returns every Position."""
    as_of = as_of.astimezone(ET)
    events = sorted(enumerate(events), key=lambda ie: (ie[1]["when"], ie[0]))
    positions, active, last_closed = [], {}, {}

    def settle_expired(upto):
        for k, pos in list(active.items()):
            if _expiry_close(pos.expiry) <= upto:
                pos.expire(_expiry_close(pos.expiry))
                del active[k]
                last_closed[k] = pos

    for _, ev in events:
        if ev["when"] > as_of:
            break
        settle_expired(ev["when"])
        key = (ev["symbol"], ev["strike"], ev["right"], ev["expiry"])
        pos = active.get(key)

        if pos is None and ev["action"] == "CLOSE":
            prev = last_closed.get(key)
            if (prev is not None and prev.status == "closed"
                    and prev.last_close == (ev["qty"], ev["price"])
                    and ev["when"] - prev.closed_at <= DUPLICATE_WINDOW):
                prev.notes.append("duplicate CLOSE alert ignored")
                continue

        if (pos is not None and ev["action"] == "OPEN"
                and ev["total"] is not None and ev["total"] == ev["qty"]):
            # Fresh OPEN while we still show size: the old exit was never posted.
            pos.missing_exit_qty += pos.held
            pos.notes.append("re-opened before an exit was posted")
            pos.held = 0
            pos.status = "closed"
            pos.closed_at = ev["when"]
            del active[key]
            last_closed[key] = pos
            pos = None

        if pos is None:
            pos = Position(key, ev["when"])
            positions.append(pos)
            active[key] = pos

        pos.apply(ev)
        if pos.status == "closed":
            del active[key]
            last_closed[key] = pos

    settle_expired(as_of)
    return positions


# ─── Daily report ────────────────────────────────────────────────────────────

def daily_report(positions, report_date):
    """
    Split positions for one trading day:
      closed  - positions whose last exit (or expiry) fell on report_date
      open    - positions still held after report_date's close
    """
    closed, still_open = [], []
    for pos in positions:
        if pos.status == "open":
            still_open.append(pos)
        elif pos.closed_at and pos.closed_at.astimezone(ET).date() == report_date:
            closed.append(pos)

    results = [p.result() for p in closed]
    greens = sorted([r for r in results if r["kind"] == "green"],
                    key=lambda r: -(r["pct"] if r["pct"] is not None else 0))
    reds = sorted([r for r in results if r["kind"] == "red"],
                  key=lambda r: (r["pct"] if r["pct"] is not None else -1000))
    flats = [r for r in results if r["kind"] == "flat"]
    unresolved = [r for r in results if r["kind"] == "unresolved"]

    open_rows = []
    for p in sorted(still_open, key=lambda p: (p.expiry, p.symbol, p.strike)):
        txt = p.short_label
        if p.held > 1:
            txt += " (%d cons)" % p.held
        open_rows.append(txt)

    parts = ["%d green" % len(greens), "%d red" % len(reds)]
    if flats:
        parts.append("%d flat" % len(flats))
    if unresolved:
        parts.append("%d unresolved" % len(unresolved))
    n = len(results)
    scoreboard = "Day: %d position%s closed — %s." % (n, "" if n == 1 else "s", ", ".join(parts))

    return {"greens": greens, "reds": reds, "flats": flats,
            "unresolved": unresolved, "still_open": open_rows,
            "scoreboard": scoreboard, "count": n}


def format_report(rep):
    lines = [r["text"] for r in rep["greens"] + rep["flats"] + rep["reds"] + rep["unresolved"]]
    if rep["count"]:
        lines.append(rep["scoreboard"])
    lines.append("📂 Still open: " + (", ".join(rep["still_open"]) if rep["still_open"] else "none"))
    return "\n".join(lines)


def is_ledger_channel(name):
    n = (name or "").lower()
    return "xim" in n and "raw" in n
