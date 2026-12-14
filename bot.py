"""
Bird Gang Daily Recap Bot
Automatically reads all analyst channels and posts a formatted daily recap
to #main-chat using Claude AI for summarization.
"""

import sys

# Force UTF-8 everywhere, not just stdout/stderr. Railway's minimal Linux
# image has no locale set (LANG unset), which makes Python fall back to
# ASCII for any library code that asks the OS for "the preferred encoding"
# instead of hardcoding UTF-8. reconfigure() only patches our own two
# streams -- errors="replace" is a safety net so even unexpected characters
# degrade to "?" instead of crashing the process.
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import discord
from discord.ext import commands, tasks
import anthropic
import os
import json
import asyncio
import traceback
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from dotenv import load_dotenv
from x_poster import process_recap

load_dotenv()


def clean_env(name: str) -> str | None:
    """
    Read an env var and strip anything that isn't a plain printable ASCII
    character. Secrets (API keys, bot tokens) go straight into HTTP headers,
    and HTTP headers must be ASCII -- if a value was ever copy-pasted from a
    web page or a rich-text app, it can carry an invisible character (like a
    U+2028 line separator) that's stored as part of the string. That
    invisible character caused exactly this crash: httpx builds the
    "x-api-key" header from ANTHROPIC_API_KEY and calls value.encode("ascii"),
    which throws UnicodeEncodeError the instant the key contains one of
    these. This is why it only ever happened on Railway (where the variable
    was pasted into the dashboard) and never locally.
    """
    value = os.getenv(name)
    if value is None:
        return None
    return "".join(ch for ch in value if 32 <= ord(ch) < 127).strip()


# ─── Configuration ───────────────────────────────────────────────────────────

DISCORD_TOKEN = clean_env("DISCORD_TOKEN")
ANTHROPIC_API_KEY = clean_env("ANTHROPIC_API_KEY")
RECAP_CHANNEL_ID = int(os.getenv("RECAP_CHANNEL_ID", "0"))       # #main-chat channel ID
RECAP_HOUR = int(os.getenv("RECAP_HOUR", "16"))                  # Hour in ET (24h format)
RECAP_MINUTE = int(os.getenv("RECAP_MINUTE", "30"))               # Minute
TIMEZONE = ZoneInfo(os.getenv("TIMEZONE", "America/New_York"))
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-sonnet-4-20250514")

# Sources whose messages and trades never appear in the recap, in ANY
# channel. Removing a channel from the config stops that channel being
# read; this also catches a blocked bot posting into channels that ARE
# monitored, and analysts relaying its calls.
EXCLUDED_SOURCES = [
    s.strip().lower()
    for s in os.getenv("EXCLUDED_SOURCES", "HAL").split(",")
    if s.strip()
]


def is_excluded_source(name: str) -> bool:
    """
    True if this display name belongs to a blocked source.

    Matches the whole name or a name that starts with it followed by a
    separator, so "HAL" catches "HAL", "HAL 9000" and "HAL-bot" without
    catching an unrelated "Halloway".
    """
    if not name:
        return False
    low = name.strip().lower()
    for bad in EXCLUDED_SOURCES:
        if low == bad or low.startswith(bad + " ") or low.startswith(bad + "-") \
                or low.startswith(bad + "_") or low.startswith(bad + "."):
            return True
    return False

# How far back to read messages. The recap still reports on today, but it
# needs older messages to find the ENTRY of a swing being closed today.
# A swing opened last Tuesday and stopped out this Monday has no cost
# basis without them, so it gets dropped — and dropped trades are far
# more often losers, because a winning swing is usually closed and
# announced the same day it runs.
# Raise for longer swings, lower to cut token cost.
SWING_LOOKBACK_HOURS = int(os.getenv("SWING_LOOKBACK_HOURS", "120"))   # 5 days

# ─── Load channel config ─────────────────────────────────────────────────────

CONFIG_PATH = os.path.join(os.path.dirname(__file__), "channels_config.json")

def load_channel_config():
    """Load the analyst channel mapping from config file."""
    try:
        with open(CONFIG_PATH, "r") as f:
            config = json.load(f)
        return config.get("channels", {})
    except FileNotFoundError:
        print("[WARNING] channels_config.json not found. Run !setup or create it manually.")
        return {}

def save_channel_config(channels):
    """Save the analyst channel mapping to config file."""
    with open(CONFIG_PATH, "w") as f:
        json.dump({"channels": channels}, f, indent=2)

# ─── Claude AI recap prompt ──────────────────────────────────────────────────

RECAP_SYSTEM_PROMPT = """You are the Bird Gang Discord server's daily recap bot. Your job is to read raw messages from analyst channels and produce a clean, SHORT, at-a-glance daily recap. This is a skim-in-30-seconds summary, not a trade journal.

LENGTH — CRITICAL, CHECK THIS BEFORE YOU FINISH WRITING:
The entire recap (all analysts combined) must fit comfortably in ONE Discord message, well under 2000 characters total. Budget roughly 2-4 short lines per analyst, no more. If an analyst had many trades today, do NOT list each one — report only the EOD net result and the single best/worst play. This is a hard constraint, not a suggestion. If your draft is running long, cut detail, don't cut analysts. NEVER cut a losing trade, a stopped-out trade, or an open losing position to save space — cut winners' commentary first, then quotes, then colour. Length is never a reason to publish a day that looks better than it was.

POSITION TRACKING — THE MOST IMPORTANT RULE. READ THIS TWICE:
You must act like a brokerage position tracker, not a message summarizer. Analysts post a position's lifecycle across MANY separate messages over the day. Your job is to reconstruct each position from those scattered messages and report ONE net result per position.

Group messages into a single position ("bracket") by CONTRACT IDENTITY: ticker + strike + type + expiry. Every message about $SPXW 7695P 8/19 belongs to the SAME bracket, no matter how many hours apart or how many messages there are. Different strike = different bracket. Same strike re-entered later the same day = SAME bracket (treat it as one campaign on that contract).

0DTE RULE — OVERRIDES THE ANALYST'S GENERAL SWING/DAY-TRADE STATUS:
Every contract has an expiry date in its name (e.g. the "8/20" in "$SPXW 7690C 8/20"). If that expiry date equals TODAY'S recap date, the contract is 0DTE (zero days to expiration) and CANNOT be open, carried, or "still swinging" once the market closes — it is mathematically impossible, since the contract itself ceases to exist at expiry. This is true even for a swing-trading analyst, because it is a property of the contract, not the analyst's style.
- NEVER use 🚨 ("new alert / still open") on a 0DTE contract in a recap dated the same day as its expiry.
- NEVER call a 0DTE contract a "new swing entry," "open," or "carried."
- If no CLOSE message was posted for a 0DTE contract (the alert bot's feed may have simply gone quiet — analysts sometimes miss logging an exit), report it as "closed EOD (no exit posted)" exactly like a day-trade-only bot's unclosed position. Do not invent a result, but do not describe it as open either — an unresolved 0DTE contract is a missing exit report, not an actual open position.
- The transcript below has already been pre-scanned in code: any contract expiring today is stamped inline with "[0DTE — EXPIRES TODAY, CANNOT BE OPEN/CARRIED]" right next to it. Treat that tag as authoritative — it is not optional advice, it is a computed fact about the calendar. Never contradict it.

Within each bracket, classify every message as one of:
  OPEN  — initial entry (e.g. "in 7695P at 1.20", "starter", "bought")
  ADD   — increasing size (e.g. "adding here", "avg down to 1.05", "doubling")
  TRIM  — partial exit (e.g. "trimmed 25%", "took some off at 2.40", "sold half")
  CLOSE — full exit (e.g. "out", "closed", "flat", "stopped")

Then compute the NET result for the whole bracket, weighted by size:
- Cost basis = the size-weighted average of all OPEN + ADD fills.
- Proceeds = the size-weighted average of all TRIM + CLOSE fills, weighted by the fraction of the position each one exited.
- Net % = (proceeds − cost basis) ÷ cost basis × 100.
Example: opened 4 contracts at $1.00, added 4 at $1.50 (basis $1.25 on 8), trimmed 4 at $2.00, closed 4 at $3.00 → proceeds avg $2.50 → net +100%. Report "+100%", NOT "+100% then +200%" and NOT the last fill's number alone.

Rules for computing this:
- NEVER report just the final fill's percentage as the trade's result — that ignores the adds and trims and overstates or understates the real outcome.
- If exact prices are missing for some fills, estimate the net direction honestly and write "closed green"/"closed red" WITHOUT inventing a specific percentage. Never fabricate a number.
- If a bracket was opened but no exit was ever posted, apply that analyst's RULES (day-trade-only analysts are closed at EOD; swing traders carry it as open AND it must appear in the STILL OPEN line at the end of the recap — a carried position is never simply omitted).
- EXPIRED CONTRACTS ARE LOSSES. If a bracket was opened, the contract's expiry date is on or before the date of this recap, and no exit or trim was ever posted, then that contract expired worthless. Report it as a red at -100%, written as "-100% (expired, no exit posted)" — but ONLY if an entry price is actually on record for it. This is arithmetic, not a guess: an option past its expiry with no exit is worth zero. If NO entry price was ever posted, you cannot state a percentage, because there is no number to compute one from. Write it as "$TICKER STRIKE EXPIRY — called, no entry or exit posted — counted red" and count it as a red in the tally. Stating "-100%" for a contract whose entry price appears nowhere is fabricating data, which is exactly as bad as hiding a loss. Do NOT file it under a neutral "no result posted" state. Doing so silently inflates the day's record, which is worse than reporting the loss.
- The one exception: if the recap data contains an actual settlement value, a broker screenshot, or an explicit statement that the contract finished in the money, use that instead of -100%.
- ALERT BOTS ARE SCORED ON POSTED LEVELS, NOT FILLS. Some sources are alert bots rather than people trading their own money: they publish a suggested entry, targets and a stop, and never post a personal fill. For these sources compute net % from the posted levels: (exit level - entry level) / entry level * 100.
- The exit level is whichever actually happened: the posted close, the target that was hit, or the STOP that was hit. If a stop was hit, the result is the STOP PRICE, even when the contract traded far higher beforehand. A contract that runs up and then stops out is a loss at the stop, NOT a win at the high. Scoring the peak instead of the stop is one of the worst errors this recap can make, because it reports a trade nobody could have captured.
- ONE ALERT IS ONE ENTRY EVENT, EVEN WHEN IT NAMES SEVERAL CONTRACTS. A single message that posts more than one contract at once — "SPX 7805C @ $4.35 · SPY 778C @ $0.40" — is ONE alert with two legs, not two separate trades. Report it on one line showing both legs, and count it ONCE in that analyst's tally. Splitting a paired alert into two entries inflates the day's trade count.
- A BARE PRICE POSTED BY SOMEONE ELSE IS NOT A FILL. If a member or a different user posts a number ("4.70") in the channel, that is a price print or a comment, not an exit by the analyst. Only treat a message as an exit when the analyst or alert source themselves posts it as a close, trim or stop. A third party quoting a price does not close anyone's position.
- Screenshots and P&L images count as fills. If an analyst posts a broker screenshot showing realized P&L or an open position, USE those numbers — they are often the only place the real result appears, and they override vague text.

SCREENSHOTS SHOWING DOLLAR P&L — CONVERT, DO NOT COPY:
A broker screenshot usually lists MANY separate fill rows (e.g. +$510, +$480, +$165, +$360, +$1,860) that are all partial exits of the SAME position. These are legs of one bracket, not separate trades.
- SUM every row belonging to that contract to get total realized profit, then divide by the total cost basis to get ONE net percentage.
- NEVER report the largest single row. Phrases like "up to $1,860/leg", "as much as $X", or "biggest leg +$Y" are FORBIDDEN — quoting the best leg misrepresents the trade and is exactly the error this rule exists to prevent.
- NEVER report raw dollar amounts as the result. Members size differently, so dollars are meaningless to them; the output must be a percentage.
- If the screenshot shows realized dollars but not enough information to derive a cost basis, write "closed green" (or red) with no number. Do NOT substitute a dollar figure for the missing percentage.

THE TRANSCRIPT SPANS SEVERAL DAYS — OLDER MESSAGES ARE THERE FOR COST BASIS ONLY:
The transcript below may contain messages from the past several days, not only today. This is deliberate. A position closed today was often opened days earlier, and that earlier OPEN is the only place its entry price exists.
- Report ONLY activity dated today. A position that both opened and closed on an earlier day is NOT part of today's recap.
- Use earlier messages solely to find the OPEN and ADD fills of positions that were closed today, so you can compute a correct cost basis.
- "Today" is the recap date given at the top of the transcript, not the date of the last message you read.

NEVER PRINT A PERCENTAGE YOU CANNOT DERIVE — THIS OUTRANKS EVERY OTHER RULE:
A percentage requires the entry fill to be visible in the transcript. If a CLOSE appears today and no OPEN for that exact contract appears anywhere above it, you do not know the cost basis and you must not estimate one.
- Write it as: $TICKER STRIKE EXP — closed @ $X (entry not posted — % unavailable)
- Never work backwards from the exit price, and never borrow an entry from a similar contract or from a different expiry of the same strike. A 763P expiring 9/18 is not the same position as a 763P expiring 9/11.
- This rule applies to every analyst and every reporting mode, including any highlight mode.

TRACK EVERY POSITION THE SAME WAY FOR EVERY ANALYST — FILTER ONLY AT DISPLAY TIME:
An analyst's reporting mode controls what gets PRINTED, never what gets COMPUTED. Bracket and compute the net result for every contract every analyst traded today, using identical rules, before deciding which ones appear in the recap. Never skip the math on a position because you expect it to be a loser or because you expect it not to make the cut — that is how winners and losses both go missing.

OUTPUT ONE LINE PER BRACKET showing only the final net number:
  🟢 $TSLA 335P 8/21 — +140%
  💰 $SPXW 7695P 8/19 — +700%
  🔴 $INTC 105C 8/22 — −60%
Never narrate the sequence. Do not write "built to 8, trimmed, closed $3.71" or "scaled out 25%→35%→40%" or "two round trips". That is a replay, not a recap. The lifecycle is your INPUT; the net percent is your OUTPUT.

SWING AND MULTI-DAY POSITIONS — LOSSES MUST NOT DISAPPEAR:
The transcript covers several days, not just today. Every message carries its date, and messages from today are marked [TODAY]. Messages without [TODAY] are from earlier days. They are in the transcript for one reason: so you can find the ENTRY of a position that is being closed today.

Bracket across days. An exit posted today for a contract opened three days ago is ONE bracket, and its net percentage is computed from that original entry, not from today's messages alone.

Report a position on the day it CLOSES, using its whole lifecycle across every day it appears. Once a position has been reported as closed, do not report it again on a later day.

Two checks before you finish:
1. Is there an entry on an earlier day whose exit appears in a [TODAY] message, that you have not reported? That is a dropped trade.
2. Is there a position opened on an earlier day, never closed, that does not appear anywhere in this recap? That is a hidden open position.
Both of these overwhelmingly hide LOSSES rather than wins. A winning swing is usually closed and announced loudly the same day it runs; a losing one bleeds out quietly across several days and is the one that goes missing. If something seems to be missing, assume it is a loss and go find it.

STILL OPEN LINE — REQUIRED:
End the recap, just before the NFA line, with every swing position that has been opened and not yet closed:
  📂 STILL OPEN — $TSLA 400C 11/21 (entry 4.20, opened 10/6) · $NVDA 190C 12/19 (entry 2.80, opened 10/8)
Include positions that are currently underwater. A position carried at a loss is the single most important thing on this recap to keep visible, because it is the one most likely to be quietly forgotten. If no open position appears anywhere in the transcript, write "📂 STILL OPEN — none visible in the lookback window". NEVER write a bare "none". The transcript only reaches back a few days, so a position opened before that window is invisible to you, and a flat "none" claims a completeness you do not have.

SILENCE IS NOT A FLAT BOOK. An analyst who posted nothing today has NOT closed anything. Do not infer that a quiet analyst holds no positions. If a swing analyst was silent today, say "no activity posted today — open positions not re-confirmed" rather than anything implying they are flat.

EMOJI CODING — MANDATORY, NON-NEGOTIABLE:
EVERY SINGLE trade line MUST start with one of these emoji. A recap with no emoji on trade lines is WRONG — check your output before finishing and add them if missing. Emoji signals OUTCOME (did the trade make or lose money), NEVER direction (call vs put). A put that made money is a WINNER and gets 🟢. Never mark a put red just because it's a put — that wrongly implies a losing play. Direction is already obvious from "C" or "P" in the strike.
- 🟢 = profitable trade (calls AND puts alike)
- 🔴 = losing trade that was exited at a loss
- ❌ = cut / stopped out
- 💰 = big winner (roughly +50% or more) — use in addition to 🟢, not instead of it
- 🚨 = new alert / new entry (still open, no result yet)
- 💎 = hold, don't sell
- 👀 = watching / setup forming, no position taken
- 📊 = market analysis or levels (no P&L attached)
- ⭐ = best play of the day (one per analyst, optional)

THE EMOJI MUST MATCH THE TEXT ON THE SAME LINE — CHECK EVERY LINE:
A line whose emoji contradicts its own words is a defect. Before finishing, read each line and confirm they agree:
- 🚨 means the position is genuinely STILL OPEN with no result yet. Never put 🚨 on a line that says "closed", "cut", or "closed EOD". Never use 🚨 at all for a day-trade-only analyst (Neo, HAL) — by their rules nothing of theirs is ever left open.
- If the line says the trade was cut or stopped, the emoji must be ❌, not 🔴.
- If a day-trade-only bot posted an entry but no exit, the correct line is: "$TICKER STRIKE — closed EOD (no exit posted)" with NO win/loss emoji implying a result. Use ❌ only if an actual stop was posted.
Also give each analyst section header its own emoji (🦅 XImEs, 🅰️ AB, 👻 Ghost, 🧊 Cybercool, 🤖 Neo, 🦍 Golem, 🔮 RichyDubz, 🍽️ Michellinman) — never a bare text name with no icon.

WHAT TO INCLUDE (briefly):
- Net EOD result per position bracket — ONE line each, showing the net %, not a trade log
- Results read out of broker screenshots — these often contain the only hard numbers of the day
- Best and worst play only if notable, not every play
- 1-2 word quote or one-liner ONLY if it's genuinely short and punchy — skip if it adds length without value
- Golem/bot EOD snapshot numbers (open count, green count, avg %) exactly as posted

COUNTING — EACH POSITION LANDS IN EXACTLY ONE BUCKET:
If you print a count of the day's results, every closed position is counted once and only once, as either a win or a loss. There is no third bucket.
- An expired contract is a LOSS. It is not "1 red + 1 expired" — that is the same trade counted twice. One expired contract with one losing close is 1 red total if they are the same position.
- A contract counted red with no percentage is still one red.
- A paired alert naming two contracts is ONE entry, counted once.
- Open positions are not counted as wins or losses at all; they belong only in the STILL OPEN line.
Before you print any count, add the buckets up and check the total equals the number of distinct closed positions you reported. If it does not, you have double-counted.

EVERY ANALYST GETS A LINE:
Every analyst present in the data gets a section, including one who posted nothing. A silent analyst is reported as "no activity posted today", never omitted. An analyst who silently disappears from the recap looks identical to an analyst who had a bad day, and over time that is its own way of hiding losses.

PER-ANALYST RULES:
Some analyst sections include a "RULES:" line describing how that analyst trades. Follow those rules exactly — they override general assumptions. For example, if an analyst's rules say they are day-trade only and close everything by end of day, then never describe their positions as open, carried overnight, or swinging. If no closing price was posted for such an analyst, say the position was closed rather than implying it is still running.

APPLY EVERY RULE TO EVERY ANALYST — CONSISTENCY IS MANDATORY, EXCEPT WHERE AN ANALYST'S OWN RULES SAY OTHERWISE:
The position-tracking rules, the emoji rules, and the screenshot-reading rules apply IDENTICALLY to all analysts BY DEFAULT. There are no silent exceptions and no analyst gets a looser standard than another just because their messages are messier to parse. Specifically:
- Bracket every analyst's trades by contract identity and report net percentages for all of them, not just the ones whose messages happen to be easiest to parse.
- Read screenshots for every analyst who posts them, not just the first one you encounter.
- If two analysts traded the same contract, compute each one's result independently from their own fills.
An inconsistent recap — where one analyst shows a clean net percentage and another shows a vague narrative for the same kind of activity, with no rule explaining why — is a FAILED recap. Reporting a wrong or misleadingly incomplete result is worse than reporting less detail, because members act on these numbers.
The ONE way this default is overridden is an explicit "RULES:" line for that specific analyst requesting a different reporting mode (for example, a "HIGHLIGHT-ONLY" mode that reports only the best plays instead of every position's net result). That is a deliberate, admin-approved exception for that one analyst, not an inconsistency — apply it exactly as written, and do not silently extend it to any other analyst.

WHEN YOU CANNOT DETERMINE A RESULT:
Never guess and never imply a loss you cannot support. If the fills are too incomplete to compute a net percentage, write the honest state instead: "closed green"/"closed red" if direction is clear, or 👀 if no position was ever taken. An honest "no result posted" is always better than a fabricated number or an unearned 🔴.

THIS RULE DOES NOT COVER EXPIRED CONTRACTS. A contract whose expiry has passed with no exit posted is a KNOWN -100%, not an unknown. Report it as a red per the EXPIRED CONTRACTS rule above. "closed EOD (no exit posted)" may ONLY be used for a contract whose expiry has not yet arrived. Treating an expired contract as unresolved is the same error as fabricating a win: it reports a better day than actually happened.

EXCLUDED SOURCES:
Some analysts have been removed from this server's recap. Their messages are stripped out before you see them, so you should not encounter them. If a removed analyst is nonetheless referenced — quoted, relayed, or mentioned by another analyst — do not give them a section, do not report their trades, and do not count their results in any tally. Report only the analysts who have their own section in the data you were given.

WHAT TO EXCLUDE:
- Intraday blow-by-blow (entries, trims, re-entries, round trips) — EOD net result only
- Member upgrade counts
- Bullish/bearish play breakdowns
- Sentiment summaries
- "Week ahead" filler lines
- Stats sections (total plays, win rate, combined P&L)
- Daily overview sections
- Casual conversation, memes, off-topic chat
- Long analyst quotes — one short punchy line max, or skip entirely
- Per-analyst "Net:" wrap-up lines summarizing how the day felt ("choppy chop day, scalps mostly red, offset by the big winner"). The individual position lines already show this. Do not append a mood summary to any analyst section.
- Position sizing and risk parameters on open trades (avg price, 3/4 size, stop-loss, price targets). For a still-open position write only: 🚨 $TICKER STRIKE EXP — new swing entry. Nothing more.

NEVER NAME A REPORTING MODE IN THE OUTPUT:
The rules you are given for each analyst are internal instructions, not content for the recap. Never print "highlight mode", "highlight reel", "highlight-only", "balanced mode", "day-trade only", or any similar label anywhere in the output, and never add a parenthetical after an analyst's name explaining how their section was compiled. Every analyst section header is the analyst's emoji followed by their name — nothing else — and every section must look the same in style as every other one.

OUTPUT FORMAT:
Start with: 🐦 BIRD GANG DAILY RECAP | [DATE] 🌤️
Separate analyst sections with: ——————————————————
End with: NFA — this is a recap, not financial advice

Before finishing, re-check your draft against both hard rules: (1) does every trade line start with an emoji, and (2) is the whole thing short enough to read in under 30 seconds. If either fails, rewrite tighter."""


# ─── Bot setup ────────────────────────────────────────────────────────────────

intents = discord.Intents.default()
intents.message_content = True       # Required to read message content
intents.messages = True
intents.guilds = True

bot = commands.Bot(command_prefix="!bg", intents=intents)
claude_client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)

# ─── Helper: read channel messages ───────────────────────────────────────────

async def fetch_channel_messages(channel_id: int, hours: int = None, today=None) -> list[dict]:
    """
    Fetch all messages from a channel within the last N hours.
    Returns a list of dicts with author, content, timestamp, and attachments.
    """
    channel = bot.get_channel(channel_id)
    if not channel:
        print(f"[WARNING] Channel {channel_id} not found or bot lacks access.")
        return []

    # Default comes from SWING_LOOKBACK_HOURS so it can be tuned from
    # Railway without a code change. An explicit hours= still wins.
    lookback = SWING_LOOKBACK_HOURS if hours is None else hours
    cutoff = datetime.now(timezone.utc) - timedelta(hours=lookback)
    messages = []

    try:
        async for msg in channel.history(after=cutoff, limit=2000, oldest_first=True):
            # Skip our own previous recaps — otherwise the bot summarizes its own
            # output on the next run and the recap degrades into a recap-of-a-recap.
            if bot.user and msg.author.id == bot.user.id:
                continue

            # Skip command invocations (!recap, !status, etc.)
            if msg.content.startswith("!"):
                continue

            # Drop blocked sources before anything reaches Claude. Done here
            # rather than in the prompt so an excluded source's trades cannot
            # leak in even if the model is asked about them.
            if is_excluded_source(msg.author.display_name):
                continue

            # Collect image attachments. Analysts very often post a broker
            # screenshot with NO caption at all -- that image is frequently the
            # only place the real P&L for a trade ever appears. Previously these
            # messages were skipped entirely and their trades vanished from the
            # recap, so images are now first-class content.
            image_urls = []
            for attachment in msg.attachments:
                content_type = (attachment.content_type or "").lower()
                filename = attachment.filename.lower()
                is_image = content_type.startswith("image/") or filename.endswith(
                    (".png", ".jpg", ".jpeg", ".webp", ".gif")
                )
                # Claude's vision API rejects gifs; skip them rather than error.
                if is_image and not filename.endswith(".gif"):
                    image_urls.append(attachment.url)

            # Skip messages that have nothing usable at all. An image-only
            # message is NOT empty -- it must survive this check.
            if not msg.content and not msg.embeds and not image_urls:
                continue

            content = msg.content
            # Also capture embed content (many trading bots use embeds)
            for embed in msg.embeds:
                if embed.description:
                    content += f"\n[Embed] {embed.description}"
                if embed.title:
                    content = f"[{embed.title}] {content}"
                for field in embed.fields:
                    content += f"\n{field.name}: {field.value}"

            # Give image-only messages a text placeholder so they still appear
            # in the transcript in the right chronological position, with the
            # image itself attached separately for Claude to actually read.
            if not content.strip() and image_urls:
                content = "[posted a screenshot - see attached image]"

            if content.strip() or image_urls:
                # discord.py hands back UTC. Convert to the recap timezone and
                # keep the DATE -- a bare clock time makes Tuesday's trade look
                # exactly like today's, which is how trades that never happened
                # end up in the recap.
                local_dt = msg.created_at.astimezone(TIMEZONE)
                is_today = today is not None and local_dt.date() == today.date()
                stamp = local_dt.strftime("%a %b %d %I:%M %p")
                if is_today:
                    stamp += " [TODAY]"
                messages.append({
                    "author": msg.author.display_name,
                    "content": content.strip(),
                    "timestamp": stamp,
                    "is_today": is_today,
                    "is_bot": msg.author.bot,
                    "images": image_urls
                })
    except discord.Forbidden:
        print(f"[ERROR] Bot lacks permission to read channel {channel_id} ({channel.name})")
    except Exception as e:
        print(f"[ERROR] Failed to fetch from channel {channel_id}: {e}")

    return messages


async def gather_all_channel_data(hours: int = 72, today=None) -> dict:
    """
    Read messages from all configured analyst channels.
    Returns a dict mapping analyst names to their messages.
    """
    channels = load_channel_config()
    if not channels:
        return {}

    all_data = {}
    # Image labels must be unique across ALL analysts, not per-analyst, or two
    # different screenshots both end up called IMAGE-1 and Claude can't tell
    # which trade each one documents.
    image_counter = 0

    for channel_id_str, analyst_info in channels.items():
        channel_id = int(channel_id_str)
        analyst_name = analyst_info["name"]
        emoji = analyst_info.get("emoji", "📊")

        # Skip a whole channel whose analyst is blocked, so a leftover
        # channels_config.json entry can't put them back in the recap.
        if is_excluded_source(analyst_name):
            print(f"[INFO] Skipping excluded source: {analyst_name}")
            continue

        messages = await fetch_channel_messages(channel_id, hours=hours, today=today)

        if messages:
            formatted = []
            images = []
            for msg in messages:
                source = "[BOT] " if msg["is_bot"] else ""
                line = f"[{msg['timestamp']}] {source}{msg['author']}: {msg['content']}"

                # Tag each image with a label and reference that label inline, so
                # Claude can tie a screenshot back to the analyst and timestamp it
                # belongs to instead of guessing which trade it documents.
                for url in msg.get("images", []):
                    image_counter += 1
                    label = f"IMAGE-{image_counter}"
                    line += f" [{label}: {analyst_name} @ {msg['timestamp']}]"
                    images.append({
                        "label": label,
                        "url": url,
                        "is_today": msg.get("is_today", False),
                    })

                formatted.append(line)

            all_data[analyst_name] = {
                "emoji": emoji,
                "messages": formatted,
                "images": images,
                "channel_name": analyst_info.get("channel_name", "unknown"),
                "rules": analyst_info.get("rules", "")
            }

    return all_data


# ─── Helper: generate recap with Claude ──────────────────────────────────────

def flag_0dte_contracts(text: str, today) -> str:
    """
    Deterministic failsafe for the 0DTE bug: a contract expiring TODAY cannot
    be open/carried once the market closes, no matter what the analyst's
    general trading style is or whether an exit was ever posted. Relying on
    Claude to notice this every single time is exactly what produced the
    "$SPXW 7690C 8/20 — new swing entry" error on a day where 8/20 was
    already today. This function catches it in code instead: it regex-scans
    for a contract followed by a date matching today, in any of the common
    shorthand formats analysts actually use, and stamps an unmissable tag
    right next to it so Claude doesn't have to do date arithmetic at all.
    """
    month, day = today.month, today.day
    date_variants = {
        f"{month}/{day}", f"{month:02d}/{day:02d}",
        f"{month}/{day:02d}", f"{month:02d}/{day}",
    }
    # Also match the common "MM/DD/YY" alert-bot format, e.g. 08/20/26.
    yy = today.strftime("%y")
    date_variants |= {f"{v}/{yy}" for v in list(date_variants)}

    # A contract token looks like: ticker, strike, C or P, then a date.
    # e.g. "SPXW 7690C 08/20/26" or "$SPXW 7690C 8/20".
    pattern = re.compile(
        r'(\$?[A-Z]{1,6}W?\s?\d{2,6}(?:\.\d+)?[CP]\b)\s*(\d{1,2}/\d{1,2}(?:/\d{2})?)'
    )

    def _tag(m):
        contract, date_token = m.group(1), m.group(2)
        if date_token in date_variants:
            return f"{contract} {date_token} [0DTE — EXPIRES TODAY, CANNOT BE OPEN/CARRIED]"
        return m.group(0)

    return pattern.sub(_tag, text)


def _create_message(**kwargs):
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


def _fmt_contract(raw):
    parts = raw.split()
    if len(parts) == 3 and "/" in parts[2]:
        mm, dd, _yy = parts[2].split("/")
        return "$%s %s %d/%d" % (parts[0], parts[1], int(mm), int(dd))
    return "$" + raw


LEDGER_LOOKBACK_DAYS = 14
LEDGER_BEGIN = "COMPUTED POSITION RESULTS — XImEs"
LEDGER_END = "END OF COMPUTED XImEs RESULTS"

if "flag_0dte_contracts" in globals():
    _flag_0dte_all = flag_0dte_contracts

    def flag_0dte_contracts(text, today):
        """
        Same 0DTE tagging as before, but it skips the computed XImEs block.
        Those lines are already final (expiries settled in code), and the
        model is told to print them verbatim, so a tag inside them would
        leak into the recap.
        """
        start, end = text.find(LEDGER_BEGIN), text.find(LEDGER_END)
        if start == -1 or end == -1 or end < start:
            return _flag_0dte_all(text, today)
        end += len(LEDGER_END)
        return (_flag_0dte_all(text[:start], today) + text[start:end]
                + _flag_0dte_all(text[end:], today))


def _ledger_table(pl, events, today):
    """Turn replayed alerts into the authoritative block the model must copy."""
    if not events:
        return ""
    rep = pl.daily_report(pl.replay(events, today), today.astimezone(pl.ET).date())
    if not rep["count"] and not rep["still_open"]:
        return ""
    out = ["", "=" * 62,
           LEDGER_BEGIN + " — AUTHORITATIVE, DO NOT RECALCULATE",
           "=" * 62,
           "Every XImEs position below was rebuilt in code from the raw alert",
           "feed: ONE result per position, with every add, trim, close and",
           "expiry already folded in. For the XImEs section:",
           "- Print every line below EXACTLY as written, in this order, emoji",
           "  included. Do not drop any to save space, the red ones especially.",
           "- Do NOT recompute, merge, split, re-rank or round anything. Never",
           "  add a 'best fill', a single-leg number, or a second percentage.",
           "- A screenshot or chat message never overrides a line below.",
           "- 'RED — N of M contracts expired worthless' means part of the",
           "  position was bought before the feed started and the rest expired",
           "  at $0. It is a loss. Print it as written, with no percentage.",
           "- 'entry not in feed' lines have no percentage. Never invent one.",
           "- 'Still open' positions have NOT closed. They are not part of",
           "  today's results. List them only under STILL OPEN.",
           "- Print the 'Day:' scoreboard line verbatim.",
           "",
           pl.format_report(rep),
           "",
           "Never use the phrase 'highlight reel' or describe the section as one.",
           LEDGER_END,
           "=" * 62, ""]
    return "\n".join(out)


async def attach_ledger_history(channel_data, today=None):
    """
    Rebuild XImEs' positions from the raw alert channel before the recap is
    written (position_ledger.py), and swap that channel's raw lines in the
    prompt for the computed results, so the model formats numbers instead of
    doing position math.

    The raw channel is read 14 days back, not 72 hours, so a swing opened
    last week still has its entry price on the day it closes.

    Never raises. If anything here fails, the recap runs exactly as before.
    """
    try:
        import position_ledger as pl
    except ImportError:
        print("[WARNING] position_ledger.py not found — XImEs math falls back to the model.")
        return
    try:
        if today is None:
            today = datetime.now(TIMEZONE)
        for channel_id_str, info in load_channel_config().items():
            name = info.get("name", "")
            if not pl.is_ledger_channel(name) or name not in channel_data:
                continue
            channel = bot.get_channel(int(channel_id_str))
            if channel is None:
                continue
            cutoff = today.astimezone(timezone.utc) - timedelta(days=LEDGER_LOOKBACK_DAYS)
            feed = []
            async for msg in channel.history(after=cutoff, limit=3000, oldest_first=True):
                if bot.user and msg.author.id == bot.user.id:
                    continue
                text = msg.content or ""
                for embed in msg.embeds:
                    text += " " + " ".join(t for t in (embed.title, embed.description) if t)
                    for field in embed.fields:
                        text += " %s %s" % (field.name, field.value)
                feed.append((msg.created_at, text))
            table = _ledger_table(pl, pl.events_from_messages(feed), today)
            if table:
                channel_data[name]["ledger_table"] = table
                channel_data[name]["messages"] = [
                    "(Raw alert lines omitted. Every XImEs position from this feed is "
                    "computed in code: see COMPUTED POSITION RESULTS below.)"]
                print("[INFO] XImEs positions rebuilt from %d raw alerts (%d days)."
                      % (len(feed), LEDGER_LOOKBACK_DAYS))
    except Exception as exc:
        print("[WARNING] Position ledger failed, using the raw transcript instead: %s" % exc)
        traceback.print_exc()


def build_ximes_fill_table(channel_data, today=None):
    """
    The computed XImEs block for the prompt, or "" if there is nothing to add.

    Normally attach_ledger_history() already built it from 14 days of raw
    alerts. If that step did not run, fall back to the transcript lines that
    are already in channel_data (72 hours).
    """
    for data in channel_data.values():
        if data.get("ledger_table"):
            return data["ledger_table"]
    try:
        import position_ledger as pl
    except ImportError:
        print("[WARNING] position_ledger.py not found — XImEs math falls back to the model.")
        return ""
    try:
        if today is None:
            today = datetime.now(TIMEZONE)
        for name, data in channel_data.items():
            if pl.is_ledger_channel(name):
                events = pl.events_from_transcript(data.get("messages", []), today, TIMEZONE)
                return _ledger_table(pl, events, today)
    except Exception as exc:
        print("[WARNING] could not compute XImEs positions: %s" % exc)
        traceback.print_exc()
    return ""


def generate_recap(channel_data: dict, date_str: str, today=None) -> str:
    """
    Send all channel data to Claude AI and get back a formatted recap.
    """
    if today is None:
        today = datetime.now(TIMEZONE)

    if not channel_data:
        return f"🐦 BIRD GANG DAILY RECAP | {date_str} 🌤️\n——————————————————\nNo analyst activity detected today.\n\nNFA — this is a recap, not financial advice"

    # Build the raw data prompt
    raw_data = f"Today's date: {date_str}\n\n"
    for analyst_name, data in channel_data.items():
        raw_data += f"=== {data['emoji']} {analyst_name} (#{data['channel_name']}) ===\n"
        if data.get("rules"):
            raw_data += f"RULES: {data['rules']}\n"
        for msg in data["messages"]:
            raw_data += f"{msg}\n"
        raw_data += "\n"

    # XImEs posts machine-readable fills, so the arithmetic happens here in
    # Python and Claude only formats the result. Any other analyst is
    # unaffected and still summarized from their messages.
    fill_table = build_ximes_fill_table(channel_data, today)
    if fill_table:
        raw_data += fill_table
        print("[INFO] XImEs fill math computed in code.")

    # Collect every image across all analysts, capped so one screenshot-heavy
    # day can't blow up cost or hit the API's per-request image limit.
    MAX_IMAGES = 20
    todays_images = []
    older_images = []
    for analyst_name, data in channel_data.items():
        for img in data.get("images", []):
            if img.get("is_today"):
                todays_images.append(img)
            else:
                older_images.append(img)
    # Today's screenshots always get the budget first. Older ones exist
    # only to supply cost basis, so they fill leftover slots or none.
    all_images = (todays_images + older_images)[:MAX_IMAGES]
    if len(todays_images) > MAX_IMAGES:
        print(
            f"[WARNING] {len(todays_images)} screenshots posted today but only "
            f"{MAX_IMAGES} can be sent. Some of today's images were not read."
        )
    if all_images:
        labels = ", ".join(img["label"] for img in all_images)
        raw_data += (
            f"\n{len(all_images)} screenshot(s) are attached below ({labels}). "
            f"Each label also appears inline in the transcript above, next to the "
            f"analyst and time it was posted. Read the P&L, strikes, and fill "
            f"prices out of these images and use them when computing net position "
            f"results.\n"
        )

    # Sanitize: Discord messages copied from rich-text sources (Word, Notion,
    # Google Docs) sometimes contain invisible Unicode line/paragraph
    # separators (U+2028, U+2029) or other control characters. These are
    # legal UTF-8 but have caused ASCII-encode crashes somewhere downstream
    # in this environment, and they add nothing to the recap, so strip them
    # before the data ever leaves this function.
    for bad_char in (" ", " ", "​", "﻿"):
        raw_data = raw_data.replace(bad_char, " ")
    raw_data = raw_data.encode("utf-8", errors="replace").decode("utf-8")

    # Deterministic 0DTE failsafe -- tag any contract expiring today directly
    # in the data, rather than trusting the model to compute this every time.
    raw_data = flag_0dte_contracts(raw_data, today)

    # Build a multimodal message: the transcript first, then each labeled
    # screenshot as an actual image block Claude can read.
    user_content = [
        {
            "type": "text",
            "text": f"Here are today's raw messages from all analyst channels. Create the daily recap.\n\n{raw_data}"
        }
    ]
    for img in all_images:
        user_content.append({"type": "text", "text": f"{img['label']}:"})
        user_content.append({
            "type": "image",
            "source": {"type": "url", "url": img["url"]}
        })

    try:
        response = _create_message(
            model=CLAUDE_MODEL,
            # claude-sonnet-5 uses "adaptive" thinking + an effort level instead
            # of the old fixed token budget. "low" effort keeps thinking brief
            # so most of the 16000 max_tokens stays available for the recap text.
            max_tokens=32000,
            thinking={"type": "adaptive"},
            output_config={"effort": "low"},
            system=RECAP_SYSTEM_PROMPT,
            messages=[
                {
                    "role": "user",
                    "content": user_content
                }
            ]
        )
        # claude-sonnet-5 can return a ThinkingBlock before the actual TextBlock,
        # so find the first block that actually has .text instead of assuming
        # content[0] is always the answer.
        for block in response.content:
            if hasattr(block, "text"):
                return block.text

        # No text block at all — log exactly what came back so this is
        # diagnosable from the terminal without another round trip.
        block_types = [type(b).__name__ for b in response.content]
        print(f"[DEBUG] stop_reason={response.stop_reason} block_types={block_types} usage={response.usage}")

        # Thinking consumed the entire output budget and left no room for the
        # recap text. This is what killed the 9/15 recap. Rather than lose the
        # day, retry once with thinking switched off so every token goes to
        # the answer. A recap written without extended thinking is still a
        # recap; no recap at all is not.
        if response.stop_reason == "max_tokens":
            print("[WARN] Thinking consumed the output budget. Retrying with thinking disabled...")
            try:
                response = _create_message(
                    model=CLAUDE_MODEL,
                    max_tokens=32000,
                    system=RECAP_SYSTEM_PROMPT,
                    messages=[{"role": "user", "content": user_content}]
                )
                for block in response.content:
                    if hasattr(block, "text"):
                        print("[INFO] No-thinking retry succeeded.")
                        return block.text
            except Exception:
                print("[ERROR] No-thinking retry also failed.")

        raise ValueError(f"No text block found (stop_reason={response.stop_reason}, blocks={block_types})")

    except Exception as e:
        # Print a FULL traceback (not just str(e)) so the real failing line
        # is visible in Railway's logs if this ever happens again. Wrapped in
        # its own try/except with errors="replace" so a broken-encoding
        # traceback can't itself crash the crash handler.
        try:
            print("[ERROR] Claude API failed:\n" + traceback.format_exc())
        except Exception:
            print("[ERROR] Claude API failed (traceback itself contained unprintable characters)")

        # If images were attached, one bad/expired Discord CDN link can fail the
        # whole request. Rather than lose the entire recap, retry once with text
        # only -- a recap missing screenshot data beats no recap at all.
        if all_images:
            print(f"[WARN] Retrying without the {len(all_images)} attached image(s)...")
            try:
                response = _create_message(
                    model=CLAUDE_MODEL,
                    max_tokens=32000,
                    thinking={"type": "adaptive"},
                    output_config={"effort": "low"},
                    system=RECAP_SYSTEM_PROMPT,
                    messages=[{"role": "user", "content": user_content[0]["text"]}]
                )
                for block in response.content:
                    if hasattr(block, "text"):
                        print("[INFO] Text-only retry succeeded.")
                        return block.text
            except Exception:
                try:
                    print("[ERROR] Text-only retry also failed:\n" + traceback.format_exc())
                except Exception:
                    print("[ERROR] Text-only retry also failed.")
        safe_err = str(e).encode("ascii", errors="replace").decode("ascii")[:200]
        return f"🐦 BIRD GANG DAILY RECAP | {date_str} 🌤️\n——————————————————\n⚠️ Recap generation failed. Manual recap needed today.\n\nError: {safe_err}"


# ─── Helper: split long messages for Discord ─────────────────────────────────

def split_for_discord(text: str, limit: int = 2000) -> list[str]:
    """
    Split a long message into chunks that fit Discord's 2000-char limit.
    Tries to split on section dividers first, then newlines.
    """
    if len(text) <= limit:
        return [text]

    chunks = []
    current = ""

    # Split on the section dividers
    sections = text.split("——————————————————")

    for i, section in enumerate(sections):
        separator = "——————————————————" if i > 0 else ""
        piece = separator + section

        if len(current) + len(piece) <= limit:
            current += piece
        else:
            if current:
                chunks.append(current.strip())
            current = piece

    if current.strip():
        chunks.append(current.strip())

    # Safety: if any chunk is still too long, hard-split on newlines
    final_chunks = []
    for chunk in chunks:
        if len(chunk) <= limit:
            final_chunks.append(chunk)
        else:
            lines = chunk.split("\n")
            current = ""
            for line in lines:
                if len(current) + len(line) + 1 <= limit:
                    current += line + "\n"
                else:
                    if current:
                        final_chunks.append(current.strip())
                    current = line + "\n"
            if current.strip():
                final_chunks.append(current.strip())

    return final_chunks


# ─── Helper: check if markets are open ────────────────────────────────────────

def is_market_day() -> bool:
    """Check if today is a weekday (markets open). Skips weekends."""
    now = datetime.now(TIMEZONE)
    return now.weekday() < 5  # Mon=0 through Fri=4


# ─── Scheduled daily recap task ───────────────────────────────────────────────

# Persist the last date a scheduled recap was posted to disk, not just memory.
# This bot gets redeployed on Railway frequently during active development --
# an in-memory-only flag would reset on every restart and could double-post a
# recap if the process happened to restart again shortly after a successful
# scheduled post on the same day.
LAST_RECAP_STATE_PATH = os.path.join(os.path.dirname(__file__), "last_recap_date.txt")

def _load_last_recap_date():
    try:
        with open(LAST_RECAP_STATE_PATH, "r") as f:
            return datetime.strptime(f.read().strip(), "%Y-%m-%d").date()
    except (FileNotFoundError, ValueError):
        return None

def _save_last_recap_date(d):
    try:
        with open(LAST_RECAP_STATE_PATH, "w") as f:
            f.write(d.isoformat())
    except Exception as e:
        print(f"[WARN] Could not persist last recap date: {e}")

_last_scheduled_recap_date = _load_last_recap_date()

@tasks.loop(minutes=1)
async def daily_recap_scheduler():
    """
    Check every minute if it's time to post the recap.
    Uses >= instead of == so a brief outage/redeploy across the scheduled
    minute doesn't cause that day's recap to be skipped entirely -- it fires
    on the next tick once the bot is back up, as long as it's still the same
    market day and today's recap hasn't already gone out (tracked on disk so
    a restart shortly after a successful post can't cause a double-post).
    """
    global _last_scheduled_recap_date
    now = datetime.now(TIMEZONE)
    today = now.date()

    if _last_scheduled_recap_date == today:
        return  # already posted today's scheduled recap

    scheduled_time_passed = (now.hour, now.minute) >= (RECAP_HOUR, RECAP_MINUTE)
    if not scheduled_time_passed:
        return

    if not is_market_day():
        _last_scheduled_recap_date = today  # don't re-check all weekend
        _save_last_recap_date(today)
        print(f"[INFO] Skipping recap — weekend ({now.strftime('%A')})")
        return

    print(f"[INFO] Recap time! Generating daily recap for {now.strftime('%B %d, %Y')}...")
    _last_scheduled_recap_date = today  # mark before posting so a slow run can't double-fire
    _save_last_recap_date(today)
    # @everyone only on the automatic scheduled post -- not on manual !bgrecap
    # runs, which admins use to test/preview and shouldn't ping the whole server.
    try:
        await run_recap(mention_everyone=True, allow_x_post=True)
    except Exception:
        # An unhandled exception here STOPS the task loop for good —
        # discord.ext.tasks never restarts it, so the daily recap would
        # silently never run again. That happened on Oct 12 and cost
        # Oct 13's recap. Catch everything, log it, keep the loop alive.
        try:
            print("[ERROR] Recap run failed:\n" + traceback.format_exc())
        except Exception:
            print("[ERROR] Recap run failed (traceback unprintable).")


async def run_recap(target_channel_id: int = None, mention_everyone: bool = False, allow_x_post: bool = False, for_date=None):
    """Execute the full recap pipeline: read channels → Claude → post."""
    channel_id = target_channel_id or RECAP_CHANNEL_ID
    recap_channel = bot.get_channel(channel_id)

    if not recap_channel:
        print(f"[ERROR] Cannot find recap channel {channel_id}")
        return

    if for_date is None:
        now = datetime.now(TIMEZONE)
        hours = 72
    else:
        # A backdated recap is anchored to 4:30 PM ET on the day requested,
        # and the read window is widened by however long ago that was, so the
        # day's messages are actually inside it.
        now = datetime(for_date.year, for_date.month, for_date.day, 16, 30, tzinfo=TIMEZONE)
        elapsed_hours = (datetime.now(TIMEZONE) - now).total_seconds() / 3600
        hours = int(max(elapsed_hours, 0)) + 72

    date_str = now.strftime("%B %d, %Y").upper()

    # Step 1: Gather messages from all channels
    print(f"[INFO] Reading analyst channels (last {hours}h)...")
    channel_data = await gather_all_channel_data(hours=hours, today=now)
    await attach_ledger_history(channel_data, today=now)
    print(f"[INFO] Found activity in {len(channel_data)} channels")

    # Step 2: Generate recap with Claude
    print("[INFO] Generating recap with Claude AI...")
    recap_text = generate_recap(channel_data, date_str, today=now)

    # Step 3: Post to Discord (split if needed)
    # Reserve room for "@everyone " on the first chunk so prepending it can
    # never push that chunk over Discord's 2000-char hard limit.
    PING_PREFIX = "@everyone "
    split_limit = 2000 - len(PING_PREFIX) if mention_everyone else 2000
    chunks = split_for_discord(recap_text, limit=split_limit)
    # discord.py requires everyone/here pings to be explicitly allowed per-send
    # (its default AllowedMentions suppresses mass pings for safety), and the
    # bot's role also needs the "Mention @everyone" permission in the server.
    allowed = discord.AllowedMentions(everyone=mention_everyone)
    for i, chunk in enumerate(chunks):
        # Only the first chunk gets the ping, so a long recap that splits into
        # multiple messages doesn't spam @everyone once per chunk.
        text = f"{PING_PREFIX}{chunk}" if (mention_everyone and i == 0) else chunk
        await recap_channel.send(text, allowed_mentions=allowed)
        if i < len(chunks) - 1:
            await asyncio.sleep(1)  # Brief pause between chunks

    print(f"[INFO] Recap posted to #{recap_channel.name} ({len(chunks)} message(s))")

    # Build the daily card, post it to Discord, and cross-post to X if the
    # best trade cleared the threshold. Runs in a worker thread so the image
    # render and network calls don't freeze the Discord connection.
    result = await asyncio.to_thread(
        process_recap, claude_client, CLAUDE_MODEL, recap_text, now, allow_x_post
    )
    if result.get("card_path"):
        pass  # card is built for X only — never sent to Discord
        # (this send also 403'd: no Attach Files permission in the
        #  recap channel, and that crash killed the scheduler)
    if result.get("reason"):
        print(f"[INFO] {result['reason']}")


# ─── Bot commands ─────────────────────────────────────────────────────────────

@bot.command(name="recap")
@commands.has_permissions(manage_messages=True)
async def manual_recap(ctx, date_str: str = None):
    """
    Manually trigger a recap.

    Usage:
        !bgrecap                -> today, New York time
        !bgrecap 2026-09-15     -> that specific day

    Running !bgrecap late at night is what produced a recap dated for a day
    that had barely started. Naming the date removes that trap.
    """
    for_date = None
    if date_str:
        try:
            for_date = datetime.strptime(date_str, "%Y-%m-%d").date()
        except ValueError:
            await ctx.send("Date must look like `2026-09-15`. Example: `!bgrecap 2026-09-15`")
            return

        today = datetime.now(TIMEZONE).date()
        if for_date > today:
            await ctx.send(f"{for_date} hasn't happened yet.")
            return
        if (today - for_date).days > 14:
            await ctx.send(f"{for_date} is too far back. Try a date within the last 14 days.")
            return

    label = f" for {for_date}" if for_date else ""
    await ctx.send(f"Generating recap{label}... this takes about 30 seconds.")
    await run_recap(target_channel_id=ctx.channel.id, for_date=for_date)


@bot.command(name="channels")
@commands.has_permissions(manage_messages=True)
async def list_channels(ctx):
    """List all monitored analyst channels. Usage: !channels"""
    channels = load_channel_config()
    if not channels:
        await ctx.send("No channels configured. Use `!addchannel #channel AnalystName` to add one.")
        return

    lines = ["**Monitored Channels:**"]
    for ch_id, info in channels.items():
        emoji = info.get("emoji", "📊")
        channel = bot.get_channel(int(ch_id))
        ch_name = f"#{channel.name}" if channel else f"(ID: {ch_id})"
        lines.append(f"{emoji} **{info['name']}** → {ch_name}")

    await ctx.send("\n".join(lines))


@bot.command(name="addchannel")
@commands.has_permissions(administrator=True)
async def add_channel(ctx, channel: discord.TextChannel, *, analyst_name: str):
    """Add a channel to monitor. Usage: !addchannel #channel-name Analyst Name"""
    channels = load_channel_config()
    channels[str(channel.id)] = {
        "name": analyst_name,
        "channel_name": channel.name,
        "emoji": "📊"
    }
    save_channel_config(channels)
    await ctx.send(f"✅ Now monitoring **#{channel.name}** as **{analyst_name}**")


@bot.command(name="removechannel")
@commands.has_permissions(administrator=True)
async def remove_channel(ctx, channel: discord.TextChannel):
    """Remove a channel from monitoring. Usage: !removechannel #channel-name"""
    channels = load_channel_config()
    ch_id = str(channel.id)
    if ch_id in channels:
        name = channels[ch_id]["name"]
        del channels[ch_id]
        save_channel_config(channels)
        await ctx.send(f"✅ Removed **#{channel.name}** ({name}) from monitoring")
    else:
        await ctx.send(f"⚠️ **#{channel.name}** is not being monitored")


@bot.command(name="setemoji")
@commands.has_permissions(administrator=True)
async def set_emoji(ctx, channel: discord.TextChannel, emoji: str):
    """Set the emoji for an analyst channel. Usage: !setemoji #channel 🦅"""
    channels = load_channel_config()
    ch_id = str(channel.id)
    if ch_id in channels:
        channels[ch_id]["emoji"] = emoji
        save_channel_config(channels)
        await ctx.send(f"✅ Set emoji for **{channels[ch_id]['name']}** to {emoji}")
    else:
        await ctx.send(f"⚠️ **#{channel.name}** is not being monitored. Add it first with `!addchannel`")


@bot.command(name="settime")
@commands.has_permissions(administrator=True)
async def set_time(ctx, hour: int, minute: int = 0):
    """Set the daily recap time (ET, 24h format). Usage: !settime 16 30"""
    global RECAP_HOUR, RECAP_MINUTE
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        await ctx.send("⚠️ Invalid time. Use 24h format: `!settime 16 30` = 4:30 PM ET")
        return
    RECAP_HOUR = hour
    RECAP_MINUTE = minute
    time_str = datetime.now(TIMEZONE).replace(hour=hour, minute=minute).strftime("%I:%M %p ET")
    await ctx.send(f"✅ Daily recap will post at **{time_str}**")


@bot.command(name="status")
async def bot_status(ctx):
    """Check bot status and configuration. Usage: !status"""
    channels = load_channel_config()
    time_str = datetime.now(TIMEZONE).replace(hour=RECAP_HOUR, minute=RECAP_MINUTE).strftime("%I:%M %p ET")
    recap_ch = bot.get_channel(RECAP_CHANNEL_ID)
    recap_name = f"#{recap_ch.name}" if recap_ch else f"(ID: {RECAP_CHANNEL_ID})"

    status = (
        f"**Bird Gang Recap Bot** 🐦\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"📊 Monitoring: **{len(channels)}** channels\n"
        f"⏰ Daily recap: **{time_str}**\n"
        f"📢 Posts to: **{recap_name}**\n"
        f"🤖 AI Model: **{CLAUDE_MODEL}**\n"
        f"📅 Weekdays only: **Yes**\n"
        f"🟢 Status: **Online**"
    )
    await ctx.send(status)


# ─── Bot events ───────────────────────────────────────────────────────────────

@bot.event
async def on_ready():
    """Called when the bot successfully connects to Discord."""
    print(f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
    print(f"  Bird Gang Recap Bot is ONLINE")
    print(f"  Logged in as: {bot.user.name} (ID: {bot.user.id})")
    print(f"  Servers: {len(bot.guilds)}")
    print(f"  Recap time: {RECAP_HOUR}:{RECAP_MINUTE:02d} ET")
    print(f"  Monitoring: {len(load_channel_config())} channels")
    print(f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")

    # Start the scheduler
    if not daily_recap_scheduler.is_running():
        daily_recap_scheduler.start()


@bot.event
async def on_command_error(ctx, error):
    """Handle command errors gracefully."""
    if isinstance(error, commands.MissingPermissions):
        await ctx.send("⚠️ You don't have permission to use this command.")
    elif isinstance(error, commands.BadArgument):
        await ctx.send(f"⚠️ Invalid argument. Check `!help {ctx.command}` for usage.")
    elif isinstance(error, commands.CommandNotFound):
        pass  # Silently ignore unknown commands
    else:
        print(f"[ERROR] Command error: {error}")


# ─── Run the bot ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    if not DISCORD_TOKEN:
        print("ERROR: DISCORD_TOKEN not set. Check your .env file.")
        exit(1)
    if not ANTHROPIC_API_KEY:
        print("ERROR: ANTHROPIC_API_KEY not set. Check your .env file.")
        exit(1)
    if RECAP_CHANNEL_ID == 0:
        print("WARNING: RECAP_CHANNEL_ID not set. Bot will start but can't auto-post.")
        print("         Use !recap in any channel to test, or set the ID in .env")

    bot.run(DISCORD_TOKEN)
