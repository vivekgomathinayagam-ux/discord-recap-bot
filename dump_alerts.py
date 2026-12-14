"""
dump_alerts.py — save the raw alert messages to a text file so we can see
exactly what the bot sees.

Run from your bot folder:

    python3 dump_alerts.py                 # today, all channels
    python3 dump_alerts.py XImEs           # today, just XImEs channels
    python3 dump_alerts.py XImEs --days 2  # last 2 days

READ ONLY. It posts nothing, changes nothing, and never touches X.
It talks to Discord's web API directly instead of logging in as the bot,
so it is safe to run while the Railway bot is online.

Output: dump_YYYY-MM-DD.txt in this folder.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

HERE = os.path.dirname(os.path.abspath(__file__))
TOKEN = os.getenv("DISCORD_TOKEN")
TZ = ZoneInfo(os.getenv("TIMEZONE", "America/New_York"))
API = "https://discord.com/api/v10"

if not TOKEN:
    sys.exit("ERROR: no DISCORD_TOKEN found in .env")


def parse_args():
    args = [a for a in sys.argv[1:]]
    days = 1
    if "--days" in args:
        i = args.index("--days")
        days = int(args[i + 1])
        del args[i:i + 2]
    name_filter = args[0].lower() if args else None
    return name_filter, days


def get(url):
    req = urllib.request.Request(url, headers={
        "Authorization": "Bot " + TOKEN,
        "User-Agent": "DiscordBot (local-dump, 1.0)",
    })
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 429:
                wait = float(e.headers.get("Retry-After", 2))
                print("   rate limited, waiting %.1fs" % wait)
                time.sleep(wait + 0.5)
                continue
            if e.code in (403, 404):
                return {"__error__": "%s - bot cannot read this channel" % e.code}
            return {"__error__": "HTTP %s" % e.code}
        except Exception as exc:
            return {"__error__": str(exc)}
    return {"__error__": "gave up after rate limits"}


def fetch_since(channel_id, cutoff_utc):
    """Newest-first pull, stopping once we pass the cutoff."""
    out = []
    before = None
    for _ in range(20):  # up to 2000 messages per channel
        url = API + "/channels/%s/messages?limit=100" % channel_id
        if before:
            url += "&before=%s" % before
        batch = get(url)
        if isinstance(batch, dict):
            return batch  # error dict
        if not batch:
            break
        stop = False
        for m in batch:
            ts = datetime.fromisoformat(m["timestamp"])
            if ts < cutoff_utc:
                stop = True
                break
            out.append(m)
        if stop or len(batch) < 100:
            break
        before = batch[-1]["id"]
        time.sleep(0.4)
    return out


def main():
    name_filter, days = parse_args()

    cfg_path = os.path.join(HERE, "channels_config.json")
    if not os.path.exists(cfg_path):
        sys.exit("ERROR: no channels_config.json in this folder.")
    channels = json.load(open(cfg_path, "r", encoding="utf-8"))["channels"]

    now_local = datetime.now(TZ)
    start_local = (now_local - timedelta(days=days - 1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    cutoff_utc = start_local.astimezone(ZoneInfo("UTC"))

    print("Window: %s  ->  now" % start_local.strftime("%a %b %d %I:%M %p"))
    if name_filter:
        print("Filter: %s" % name_filter)
    print("")

    lines = []
    lines.append("RAW ALERT DUMP")
    lines.append("Window: %s to %s" % (
        start_local.strftime("%a %b %d %Y %I:%M %p"),
        now_local.strftime("%a %b %d %Y %I:%M %p"),
    ))
    lines.append("=" * 70)

    total = 0
    for cid, meta in channels.items():
        label = meta.get("name", "?")
        if name_filter and name_filter not in label.lower():
            continue

        print("Reading %s ..." % label, end=" ", flush=True)
        msgs = fetch_since(cid, cutoff_utc)

        lines.append("")
        lines.append("=" * 70)
        lines.append("CHANNEL: %s  (#%s)" % (label, meta.get("channel_name", "?")))
        lines.append("=" * 70)

        if isinstance(msgs, dict):
            print("SKIPPED (%s)" % msgs.get("__error__"))
            lines.append("[could not read: %s]" % msgs.get("__error__"))
            continue

        msgs.reverse()  # oldest first, the way the day actually happened
        print("%d messages" % len(msgs))
        total += len(msgs)

        if not msgs:
            lines.append("[no messages in this window]")

        for m in msgs:
            ts = datetime.fromisoformat(m["timestamp"]).astimezone(TZ)
            author = m.get("author", {}).get("global_name") \
                or m.get("author", {}).get("username", "?")
            content = (m.get("content") or "").strip()

            lines.append("")
            lines.append("[%s] %s:" % (ts.strftime("%a %b %d %I:%M:%S %p"), author))
            if content:
                lines.append(content)

            for a in m.get("attachments", []):
                lines.append("  <ATTACHMENT: %s>" % a.get("filename", "image"))
            for e in m.get("embeds", []):
                t = e.get("title") or ""
                d = e.get("description") or ""
                if t or d:
                    lines.append("  <EMBED: %s %s>" % (t, d[:300]))
            if not content and not m.get("attachments") and not m.get("embeds"):
                lines.append("  <no text>")

        time.sleep(0.4)

    out_path = os.path.join(HERE, "dump_%s.txt" % now_local.strftime("%Y-%m-%d"))
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    print("")
    print("Wrote %d messages to %s" % (total, os.path.basename(out_path)))
    print("Upload that file and I'll build the fill parser against it.")


main()
