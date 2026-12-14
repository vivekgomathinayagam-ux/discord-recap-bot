# Discord Recap Bot

A Python Discord bot that reads trading-alert channels and, once per trading day, writes an end-of-day recap with the Claude API. It can also render a recap card image and post it to X.

> Showcase copy. The live bot runs from a private repository. API keys, the server's channel configuration, and one font file are intentionally left out, so this copy is for reading, not for running as-is.

## What it does

- Pulls the day's messages from configured Discord channels
- Flags 0DTE option contracts and builds fill tables from the alerts
- Keeps a position ledger, and computes fill math in code instead of leaving it to the model
- Sends the day's data to the Anthropic Claude API to write the recap, then splits it to fit Discord's message limit
- Runs on a daily schedule on market days, with a manual `!recap` command
- Commands to list, add and remove channels, set emoji and recap time, and check bot status
- Renders a recap card image (Pillow) and posts it to X (Tweepy)

## Stack

Python, discord.py, Anthropic API, Pillow, Tweepy, python-dotenv. Runs as a worker process (see `Procfile`).

## Files

- `bot.py`: main bot, scheduler and commands
- `fills.py`, `position_ledger.py`: fill and position logic
- `card_render.py`, `card_template.png`: recap card image
- `x_poster.py`: posting to X
- `requirements.txt`, `Procfile`: dependencies and process definition
- `apply_*.py`, `fix_*.py`, `add_*.py`, `remove_*.py` and `*.bak` files: one-off patch scripts and backups kept from development history

## Configuration

Set through environment variables: Discord bot token, Anthropic API key, recap channel, schedule, timezone and model. Never commit a `.env` file; the `.gitignore` blocks it.

Built by Vivek Gomathinayagam.
