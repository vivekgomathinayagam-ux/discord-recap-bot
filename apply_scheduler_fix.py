"""
apply_scheduler_fix.py — fixes why no recap posted on Oct 13.

WHAT THE RAILWAY LOGS SHOW

Oct 12, 23:55 UTC:
    [INFO] Recap posted to #daily-recap (1 message(s))      <- recap fine
    [CARD][INFO] Rendered /app/recap_card.png (1 trades)    <- card fine
    await recap_channel.send(file=discord.File(...))
    discord.errors.Forbidden: 403 Forbidden (50013): Missing Permissions
    ERROR discord.ext.tasks: Unhandled exception in internal
          background task 'daily_recap_scheduler'.

Three problems, in the order they bit:

1. THE CARD WAS STILL BEING SENT TO DISCORD.
   You asked for that removed on Oct 7. The live bot.py still has it at
   line 989, and the bot has no Attach Files permission in the recap
   channel, so the send failed with a 403.

2. THAT CRASH KILLED THE SCHEDULER PERMANENTLY.
   discord.ext.tasks does NOT restart a loop after an unhandled
   exception. The task died on Oct 12 and never ran again — which is why
   Oct 13 produced nothing. The bot stayed online the whole time; it just
   had no scheduler left. This is the serious one: ANY future exception
   in run_recap would do the same, silently, with no alert.

3. UNPRICED LOSSES WERE BEING THROWN AWAY.
   [X][WARN] Skipping malformed trade row:
       {'analyst': 'Neo', 'contract': 'SPX 7805C/778C',
        'pct': None, 'result': 'red'}
   The accuracy patch told the model to return pct=null for a known loss
   with no computable number, and card_render was taught to count those,
   but the validator in x_poster still demanded a float and discarded
   them — dropping exactly the losses that patch was meant to surface.

This patch finds the lines in bot.py by content rather than by exact
text, because the live file has drifted from the copy I have.

Run it once:   python3 apply_scheduler_fix.py
Backs up first. If anything doesn't match, nothing changes.
"""

import os
import shutil
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))

CARD_SEND = "recap_channel.send(file=discord.File("
SCHED_CALL = "await run_recap(mention_everyone=True, allow_x_post=True)"


def rewrite_bot(src: str):
    """Returns (new_src, [applied]) or raises ValueError describing the problem."""
    lines = src.split("\n")

    n_card = sum(1 for ln in lines if CARD_SEND in ln)
    n_sched = sum(1 for ln in lines if ln.strip() == SCHED_CALL)
    problems = []
    if n_card != 1:
        problems.append(f"  [card send] found {n_card} lines containing "
                        f"{CARD_SEND!r}, expected 1")
    if n_sched != 1:
        problems.append(f"  [scheduler call] found {n_sched} lines equal to "
                        f"{SCHED_CALL!r}, expected 1")
    if problems:
        raise ValueError("\n".join(problems))

    out, applied, i = [], [], 0
    while i < len(lines):
        line = lines[i]
        indent = line[: len(line) - len(line.lstrip())]

        if CARD_SEND in line:
            out.append(indent + "pass  # card is built for X only — never sent to Discord")
            out.append(indent + "# (this send also 403'd: no Attach Files permission in the")
            out.append(indent + "#  recap channel, and that crash killed the scheduler)")
            applied.append("card no longer sent to Discord")
            i += 1
            # drop the companion log line if it is there
            if i < len(lines) and "Daily card posted to Discord" in lines[i]:
                i += 1
            continue

        if line.strip() == SCHED_CALL:
            out.append(indent + "try:")
            out.append(indent + "    " + SCHED_CALL)
            out.append(indent + "except Exception:")
            out.append(indent + "    # An unhandled exception here STOPS the task loop for good —")
            out.append(indent + "    # discord.ext.tasks never restarts it, so the daily recap would")
            out.append(indent + "    # silently never run again. That happened on Oct 12 and cost")
            out.append(indent + "    # Oct 13's recap. Catch everything, log it, keep the loop alive.")
            out.append(indent + "    try:")
            out.append(indent + '        print("[ERROR] Recap run failed:\\n" + traceback.format_exc())')
            out.append(indent + "    except Exception:")
            out.append(indent + '        print("[ERROR] Recap run failed (traceback unprintable).")')
            applied.append("scheduler survives any failure")
            i += 1
            continue

        out.append(line)
        i += 1

    return "\n".join(out), applied


# ══════════════════════ x_poster.py ══════════════════════

VAL_OLD = '''        clean_trades = []
        for t in data.get("trades") or []:
            try:
                raw = t["pct"]
                if isinstance(raw, str):
                    raw = (raw.replace("%", "").replace("+", "")
                              .replace("\\u2212", "-").replace("\\u2013", "-").strip())
                clean_trades.append({
                    "analyst": str(t.get("analyst", ""))[:10],
                    "contract": str(t.get("contract", ""))[:16],
                    "pct": float(raw),
                })
            except (KeyError, TypeError, ValueError):
                print(f"[X][WARN] Skipping malformed trade row: {t!r}")

        clean_trades.sort(key=lambda t: -t["pct"])'''

VAL_NEW = '''        clean_trades = []
        for t in data.get("trades") or []:
            analyst = str(t.get("analyst", ""))[:10]
            contract = str(t.get("contract", ""))[:16]
            raw = t.get("pct")
            result = (t.get("result") or "").strip().lower()

            # A known loss with no computable percentage is still a real
            # result — called but never priced, or expired with no entry on
            # record. Keep it with pct=None so it reaches the win/loss tally.
            # Discarding these was dropping exactly the losses the recap is
            # supposed to surface.
            if raw is None:
                if result in ("red", "green", "loss", "win", "loser", "winner"):
                    clean_trades.append({"analyst": analyst, "contract": contract,
                                         "pct": None, "result": result})
                else:
                    print(f"[X][WARN] Row has no number and no result: {t!r}")
                continue

            try:
                if isinstance(raw, str):
                    raw = (raw.replace("%", "").replace("+", "")
                              .replace("\\u2212", "-").replace("\\u2013", "-").strip())
                clean_trades.append({"analyst": analyst, "contract": contract,
                                     "pct": float(raw), "result": result})
            except (TypeError, ValueError):
                print(f"[X][WARN] Skipping malformed trade row: {t!r}")

        # Best first; rows with no number sort to the end.
        clean_trades.sort(
            key=lambda t: -t["pct"] if isinstance(t["pct"], (int, float)) else float("inf")
        )'''

BEST_OLD = '''        best = trades[0]
        pct, label = best["pct"], best["contract"]'''

BEST_NEW = '''        # The X threshold needs a real number, so pick the best trade that
        # actually has one. Unpriced reds still reach the card tally.
        numeric = [t for t in trades if isinstance(t.get("pct"), (int, float))]
        if not numeric:
            return _result(card_path=card_path, trades=trades,
                           reason="No trade with a computable percentage today.")
        best = numeric[0]
        pct, label = best["pct"], best["contract"]'''

XP_EDITS = [
    ("keep unpriced losses", VAL_OLD, VAL_NEW),
    ("threshold uses a real number", BEST_OLD, BEST_NEW),
]


def main():
    bot = os.path.join(HERE, "bot.py")
    xp = os.path.join(HERE, "x_poster.py")

    for p in (bot, xp):
        if not os.path.exists(p):
            sys.exit(f"ERROR: {os.path.basename(p)} not found. Run this from your bot folder.")

    bot_src = open(bot, encoding="utf-8").read()
    xp_src = open(xp, encoding="utf-8").read()

    if "scheduler survives any failure" in bot_src or "keep the loop alive" in bot_src:
        sys.exit("Nothing to do — this patch is already applied.")

    problems = []
    try:
        new_bot, applied_bot = rewrite_bot(bot_src)
    except ValueError as e:
        problems.append("bot.py:\n" + str(e))
        new_bot, applied_bot = None, []

    for name, old, _ in XP_EDITS:
        n = xp_src.count(old)
        if n != 1:
            problems.append(f"x_poster.py: [{name}] found {n} matches, expected 1")

    if problems:
        print("STOPPED — files don't look the way I expected.")
        print("Nothing was changed. Details:\n")
        print("\n".join(problems))
        print("\nSend this output back and I'll adjust.")
        sys.exit(1)

    stamp = f"{datetime.now():%Y%m%d_%H%M%S}"
    shutil.copy2(bot, os.path.join(HERE, f"bot_backup_{stamp}.py"))
    shutil.copy2(xp, os.path.join(HERE, f"x_poster_backup_{stamp}.py"))

    open(bot, "w", encoding="utf-8").write(new_bot)
    for name in applied_bot:
        print(f"  applied: bot.py — {name}")

    for name, old, new in XP_EDITS:
        xp_src = xp_src.replace(old, new, 1)
        print(f"  applied: x_poster.py — {name}")
    open(xp, "w", encoding="utf-8").write(xp_src)

    import py_compile
    for path in (bot, xp):
        try:
            py_compile.compile(path, doraise=True)
        except py_compile.PyCompileError as e:
            shutil.copy2(os.path.join(HERE, f"{os.path.basename(path)[:-3]}_backup_{stamp}.py"), path)
            sys.exit(f"ERROR: {os.path.basename(path)} didn't compile — backup restored.\n{e}")

    print(f"\nDone. Backups saved with timestamp {stamp}.")
    print("Both files compile cleanly.")


if __name__ == "__main__":
    main()
