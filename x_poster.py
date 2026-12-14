"""
x_poster.py — cross-posts the Bird Gang daily recap to X (Twitter),
but ONLY when the day's best single trade cleared a threshold.

This lives in its own file on purpose. bot.py calls one function here.
If anything in this file breaks, the Discord recap still posts normally.

Reads these from .env (see SETUP-X.md):
    X_ENABLED, X_DRY_RUN, X_MIN_TRADE_PCT, X_LINK_EVERY_N,
    DISCORD_INVITE_URL, X_API_KEY, X_API_SECRET,
    X_ACCESS_TOKEN, X_ACCESS_TOKEN_SECRET
"""

import os
import json
import traceback
from datetime import datetime

# ─── Settings ────────────────────────────────────────────────────────────────


def _clean(name: str, default: str = "") -> str:
    """
    Same trick bot.py uses: strip non-ASCII junk out of env vars.
    Keys pasted into a dashboard can carry invisible characters that
    blow up when they get put into an HTTP header.
    """
    value = os.getenv(name, default)
    if value is None:
        return default
    return "".join(ch for ch in value if 32 <= ord(ch) < 127).strip()


def _flag(name: str, default: str) -> bool:
    return _clean(name, default).lower() in ("true", "1", "yes", "on")


# Master switch. Leave false until you've watched a few dry runs.
X_ENABLED = _flag("X_ENABLED", "false")

# When true, everything runs but nothing is actually posted to X.
# The post text is printed to your logs instead. Start here.
X_DRY_RUN = _flag("X_DRY_RUN", "true")

# The threshold. 70 means "post only if the best trade beat +70%".
X_MIN_TRADE_PCT = float(_clean("X_MIN_TRADE_PCT", "70") or 70)

# Include the Discord invite link on every Nth qualifying post.
# 3 = roughly every third post. Set to 1 for every post, 0 for never.
X_LINK_EVERY_N = int(_clean("X_LINK_EVERY_N", "3") or 3)

DISCORD_INVITE_URL = _clean("DISCORD_INVITE_URL", "")

X_API_KEY = _clean("X_API_KEY")
X_API_SECRET = _clean("X_API_SECRET")
X_ACCESS_TOKEN = _clean("X_ACCESS_TOKEN")
X_ACCESS_TOKEN_SECRET = _clean("X_ACCESS_TOKEN_SECRET")

STATE_PATH = os.path.join(os.path.dirname(__file__), "x_state.json")

MAX_POST_CHARS = 280
# X wraps every link in t.co, so any link costs exactly 23 characters
# toward the limit no matter how long the real URL is.
LINK_CHAR_COST = 23


# ─── Small state file (prevents double-posting) ──────────────────────────────


def _load_state() -> dict:
    try:
        with open(STATE_PATH, "r") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {"last_posted_date": "", "post_count": 0}


def _save_state(state: dict) -> None:
    try:
        with open(STATE_PATH, "w") as f:
            json.dump(state, f, indent=2)
    except Exception as e:
        # Not fatal. Worst case we lose the duplicate guard for one day.
        print(f"[X][WARN] Could not save state file: {e}")


# ─── Step 1: pull the numbers out of the recap ───────────────────────────────

ANALYSIS_PROMPT = """You will be given a finished daily trading recap from a Discord server.

Return ONLY a JSON object. No preamble, no markdown code fences, no explanation.

Shape:
{
  "trades": [
    {"analyst": "XImEs", "contract": "SPY 775C 0DTE", "pct": 155},
    {"analyst": "Neo", "contract": "SPX 7800P", "pct": 100}
  ],
  "teaser": "a short promo line, rules below"
}

Rules for trades:
- Include EVERY closed trade that states an explicit net percentage.
- Ignore open positions, watchlist entries, and market-analysis lines.
- Ignore any line like "closed green" that has no specific number.
- A line marked expired with no exit posted IS a closed trade at -100. Include
  it with "pct": -100. These are real losses and must appear in the tally.
- "contract" must be 16 characters or fewer, formatted like the examples:
  ticker, strike+C/P, then expiry or 0DTE. Drop anything that doesn't fit.
- "pct" must be a plain number, no % sign and no quotes. 155 or -46.
- "analyst" is the analyst's display name, 10 characters or fewer.
- Sort highest percentage first.
- Include losing trades and stopped-out trades. Do NOT return winners only.
  The card is meant to show the real day, big losses included.
- A trade that is a known loss but has NO computable percentage — called but
  never priced, or expired with no entry on record — is returned with
  "pct": null and "result": "red". Never invent a number for it. It will be
  counted in the win/loss tally without being drawn as a row.
- A single alert naming two contracts is ONE trade, not two.
- If no closed trade has an explicit percentage, return "trades": [].

Rules for teaser:
- Under 170 characters. This is a hard cap, not a target.
- Mention the best trade's contract and its result. Do not list other trades.
- No links. No @ mentions. At most one hashtag. At most one emoji.
- Do NOT claim the result is typical, repeatable, or a prediction.
- Do not invent any number that is not in the recap."""


def extract_trades(claude_client, model: str, recap_text: str) -> dict | None:
    """
    Ask Claude to read the finished recap and hand back structured data.

    Why a second call instead of pattern-matching the text: the recap is
    free-form prose that changes shape day to day. Searching it for "%"
    signs works until the day it doesn't, and it fails silently. Asking
    for JSON gives us something we can actually check.

    Returns {"best_trade": {...} | None, "teaser": str} or None on failure.
    """
    try:
        response = claude_client.messages.create(
            model=model,
            max_tokens=1000,
            system=ANALYSIS_PROMPT,
            messages=[{"role": "user", "content": recap_text}],
        )

        raw = ""
        for block in response.content:
            if hasattr(block, "text"):
                raw = block.text
                break

        if not raw:
            print("[X][WARN] Analysis call returned no text.")
            return None

        # Strip markdown fences if the model wrapped the JSON anyway.
        cleaned = raw.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.split("```")[1]
            if cleaned.startswith("json"):
                cleaned = cleaned[4:]
            cleaned = cleaned.strip()

        data = json.loads(cleaned)

        # Validate rather than trust. One malformed row must not crash the bot.
        clean_trades = []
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
                              .replace("\u2212", "-").replace("\u2013", "-").strip())
                clean_trades.append({"analyst": analyst, "contract": contract,
                                     "pct": float(raw), "result": result})
            except (TypeError, ValueError):
                print(f"[X][WARN] Skipping malformed trade row: {t!r}")

        # Best first; rows with no number sort to the end.
        clean_trades.sort(
            key=lambda t: -t["pct"] if isinstance(t["pct"], (int, float)) else float("inf")
        )
        data["trades"] = clean_trades
        return data

    except Exception:
        print("[X][ERROR] Analysis call failed:\n" + traceback.format_exc())
        return None


# ─── Step 2: build the post text ─────────────────────────────────────────────


def build_post_text(teaser: str, date_label: str, include_link: bool) -> str:
    """
    Assemble the final post and guarantee it fits in 280 characters.
    The teaser gets trimmed if anything has to give, never the date
    or the link.
    """
    tail = f"Best play of {date_label}."

    link_cost = 0
    if include_link and DISCORD_INVITE_URL:
        link_cost = LINK_CHAR_COST + 1  # +1 for the space before it

    # 2 = the blank line between teaser and tail
    budget = MAX_POST_CHARS - len(tail) - link_cost - 2

    teaser = (teaser or "").strip()
    if len(teaser) > budget:
        teaser = teaser[: max(0, budget - 1)].rstrip() + "…"

    text = f"{teaser}\n\n{tail}"
    if include_link and DISCORD_INVITE_URL:
        text += f" {DISCORD_INVITE_URL}"

    return text


def _should_include_link(post_count: int) -> bool:
    """Link on every Nth post. 0 disables links entirely."""
    if X_LINK_EVERY_N <= 0 or not DISCORD_INVITE_URL:
        return False
    return post_count % X_LINK_EVERY_N == 0


# ─── Step 3: actually post ───────────────────────────────────────────────────


def _post_to_x(text: str) -> bool:
    """Send the post. Returns True on success."""
    missing = [
        name
        for name, val in (
            ("X_API_KEY", X_API_KEY),
            ("X_API_SECRET", X_API_SECRET),
            ("X_ACCESS_TOKEN", X_ACCESS_TOKEN),
            ("X_ACCESS_TOKEN_SECRET", X_ACCESS_TOKEN_SECRET),
        )
        if not val
    ]
    if missing:
        print(f"[X][ERROR] Missing credentials: {', '.join(missing)}")
        return False

    try:
        import tweepy
    except ImportError:
        print("[X][ERROR] tweepy is not installed. Run: pip install tweepy")
        return False

    try:
        client = tweepy.Client(
            consumer_key=X_API_KEY,
            consumer_secret=X_API_SECRET,
            access_token=X_ACCESS_TOKEN,
            access_token_secret=X_ACCESS_TOKEN_SECRET,
        )
        response = client.create_tweet(text=text)
        post_id = response.data.get("id") if response.data else "unknown"
        print(f"[X][INFO] Posted to X (id: {post_id})")
        return True
    except Exception:
        print("[X][ERROR] Post to X failed:\n" + traceback.format_exc())
        return False


# ─── The one function bot.py calls ───────────────────────────────────────────


def _result(**kw) -> dict:
    out = {"card_path": None, "x_posted": False, "x_text": None,
           "reason": "", "best_pct": None, "best_label": None, "trades": []}
    out.update(kw)
    return out


def process_recap(
    claude_client,
    model: str,
    recap_text: str,
    now: datetime,
    allow_x_post: bool = False,
    force: bool = False,
) -> dict:
    """
    The single function bot.py calls after posting the recap to Discord.

      1. Pulls every closed trade out of the recap as structured data
      2. Renders the daily card PNG
      3. If the best trade clears the threshold, posts to X

    Returns a dict. "card_path" is the PNG to attach in Discord (or None).
    Never raises — the Discord recap has already gone out by this point.
    """
    try:
        # Hard stops FIRST, before any API call or image render, so that
        # while the feature is off this function costs nothing and
        # produces nothing. The card is never sent to Discord.
        if not allow_x_post:
            return _result(reason="X posting not requested for this run.")

        if not X_ENABLED:
            return _result(reason="X posting is off (X_ENABLED=false).")

        if "Recap generation failed" in recap_text or "No analyst activity" in recap_text:
            return _result(reason="Recap has no usable content.")

        data = extract_trades(claude_client, model, recap_text)
        if not data:
            return _result(reason="Could not analyze the recap.")

        trades = data.get("trades") or []
        if not trades:
            return _result(reason="No closed trade with an explicit percentage.")

        # ── Build the card ────────────────────────────────────────────────
        card_path = None
        try:
            import card_render
            date_str = f"{now.strftime('%b').upper()} {now.day}, {now.year}"
            card_path = card_render.render_card(
                rows=card_render.select_rows(trades),
                date_str=date_str,
                footer=card_render.build_footer(trades),
            )
            print(f"[CARD][INFO] Rendered {card_path} ({len(trades)} trades)")
        except Exception:
            print("[CARD][ERROR] Card render failed:\n" + traceback.format_exc())

        # The X threshold needs a real number, so pick the best trade that
        # actually has one. Unpriced reds still reach the card tally.
        numeric = [t for t in trades if isinstance(t.get("pct"), (int, float))]
        if not numeric:
            return _result(card_path=card_path, trades=trades,
                           reason="No trade with a computable percentage today.")
        best = numeric[0]
        pct, label = best["pct"], best["contract"]

        # ── Decide on X ───────────────────────────────────────────────────
        today = now.strftime("%Y-%m-%d")
        state = _load_state()
        if state.get("last_posted_date") == today and not force:
            return _result(card_path=card_path, trades=trades,
                           best_pct=pct, best_label=label,
                           reason=f"Already posted to X today ({today}).")

        if pct < X_MIN_TRADE_PCT:
            return _result(
                card_path=card_path, trades=trades, best_pct=pct, best_label=label,
                reason=f"Best trade {label} at {pct:+.0f}% is under the "
                       f"{X_MIN_TRADE_PCT:.0f}% threshold.")

        post_count = state.get("post_count", 0)
        include_link = _should_include_link(post_count)
        date_label = f"{now.strftime('%b')} {now.day}"
        text = build_post_text(data.get("teaser", ""), date_label, include_link)

        print(f"[X][INFO] Best trade {label} at {pct:+.0f}% clears the threshold.")
        print(f"[X][INFO] Post text ({len(text)} chars, link={include_link}):")
        print("-" * 50); print(text); print("-" * 50)

        if X_DRY_RUN:
            print("[X][INFO] DRY RUN - nothing was actually posted.")
            return _result(card_path=card_path, trades=trades, x_text=text,
                           best_pct=pct, best_label=label,
                           reason="DRY RUN - would have posted this.")

        if _post_to_x(text):
            state["last_posted_date"] = today
            state["post_count"] = post_count + 1
            _save_state(state)
            return _result(card_path=card_path, trades=trades, x_text=text,
                           x_posted=True, best_pct=pct, best_label=label,
                           reason="Posted to X.")

        return _result(card_path=card_path, trades=trades, x_text=text,
                       best_pct=pct, best_label=label,
                       reason="Threshold cleared but the post failed - check logs.")

    except Exception:
        print("[X][ERROR] Unexpected failure:\n" + traceback.format_exc())
        return _result(reason="Unexpected error - check logs.")


# Kept so older patches that imported the previous name still work.
def maybe_post_recap_to_x(claude_client, model, recap_text, now, force=False):
    return process_recap(claude_client, model, recap_text, now,
                         allow_x_post=True, force=force)
