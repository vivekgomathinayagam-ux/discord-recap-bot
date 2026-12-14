"""
card_render.py — draws the Bird Gang daily recap card.

Takes a background template (your artwork with the data area blanked)
and draws the date, the trade rows and the footer stats on top.

Nothing here uses emoji fonts: the leaf icons are drawn as shapes, so
this renders identically on your Mac and on Railway's Linux container.
"""

import os
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))

# ─── Brand palette (sampled from the card you posted) ────────────────────────
WHITE        = (255, 255, 255)
GREEN_TEXT   = (163, 239, 171)
GREEN_PCT    = (148, 239, 161)
GREEN_LEAF   = (141, 235, 153)
RED_PCT      = (231, 86, 91)
RED_LEAF     = (251, 75, 81)
GREY_FOOT    = (205, 208, 207)

# ─── Layout (measured off your existing card, 1678x937) ──────────────────────
DATE_POS      = (54, 101)
ROW_Y0        = 209          # top of first row's glyphs
ROW_PITCH     = 65.8
MAX_ROWS      = 8            # the panel fits 8; "best fills shown" covers the rest
COL_ANALYST   = 55
COL_CONTRACT  = 242
COL_PCT_RIGHT = 745          # percentages are right-aligned to this x
LEAF_X        = 774
LEAF_W        = 33
FOOTER_POS    = (55, 786)

# Regions that change daily and get blanked before redrawing.
# Header, "Not financial advice", the BIRD GANG TRADING badge and the
# artwork are all left untouched.
WIPE_REGIONS = [
    (50, 96, 540, 148),      # date line
    (50, 195, 830, 718),     # trade rows
    (50, 776, 952, 824),     # footer stats
]

FONT_CANDIDATES = [
    os.path.join(HERE, "fonts", "DejaVuSansMono-Bold.ttf"),
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
    "/System/Library/Fonts/Menlo.ttc",
    "/Library/Fonts/Courier New Bold.ttf",
]


def _font(size: int) -> ImageFont.FreeTypeFont:
    for path in FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    raise RuntimeError(
        "No monospace font found. Put DejaVuSansMono-Bold.ttf in a 'fonts' "
        "folder next to this file."
    )


def _blank_dynamic_areas(img: Image.Image) -> None:
    """
    Clear the changing regions. Fills with the panel's base colour plus a
    little noise, then feathers the edges so the cleared block doesn't show
    as a rectangle against the surrounding texture.

    Only needed when building the template. The daily render draws straight
    onto the already-blank template.
    """
    import random
    base = (7, 14, 12)
    feather = 18
    px = img.load()
    rnd = random.Random(7)          # fixed seed = byte-identical every run

    for (x0, y0, x1, y1) in WIPE_REGIONS:
        for y in range(y0, y1):
            for x in range(x0, x1):
                # distance to the nearest edge of this region
                dist = min(x - x0, x1 - 1 - x, y - y0, y1 - 1 - y)
                alpha = 1.0 if dist >= feather else dist / feather
                n = rnd.randint(-2, 3)
                tgt = (base[0] + n, base[1] + n, base[2] + n)
                cur = px[x, y]
                px[x, y] = tuple(
                    max(0, min(255, int(cur[i] * (1 - alpha) + tgt[i] * alpha)))
                    for i in range(3)
                )


def _draw_leaf(d: ImageDraw.ImageDraw, x: int, y: int, color, up: bool) -> None:
    """
    A small leaf glyph. 'up' draws the winner leaf tilted one way,
    'down' mirrors it for losers. Drawn, not typed, so no emoji font needed.
    """
    w = LEAF_W
    h = int(w * 0.95)
    if up:
        pts = [(x + w * 0.95, y), (x + w * 0.30, y + h * 0.18),
               (x, y + h * 0.72), (x + w * 0.22, y + h),
               (x + w * 0.80, y + h * 0.62), (x + w * 0.95, y)]
        rib = [(x + w * 0.92, y + h * 0.06), (x + w * 0.10, y + h * 0.90)]
    else:
        pts = [(x + w * 0.05, y), (x + w * 0.70, y + h * 0.18),
               (x + w, y + h * 0.72), (x + w * 0.78, y + h),
               (x + w * 0.20, y + h * 0.62), (x + w * 0.05, y)]
        rib = [(x + w * 0.08, y + h * 0.06), (x + w * 0.90, y + h * 0.90)]
    d.polygon(pts, fill=color)
    d.line(rib, fill=(10, 20, 16), width=2)


def render_card(
    rows: list[dict],
    date_str: str,
    footer: str,
    bg_path: str = None,
    out_path: str = None,
) -> str:
    """
    rows   : [{"analyst": "XImEs", "contract": "SPY 775C 0DTE", "pct": 155.0}, ...]
             Already sorted best-first and trimmed to MAX_ROWS by the caller.
    date_str: "OCT 7, 2026"
    footer : "XImEs 5W / 3R  ·  Neo 2W / 0R  ·  best fills shown"
    """
    bg_path = bg_path or os.path.join(HERE, "card_template.png")
    out_path = out_path or os.path.join(HERE, "recap_card.png")

    img = Image.open(bg_path).convert("RGB")
    _blank_dynamic_areas(img)
    d = ImageDraw.Draw(img)

    f_date = _font(42)
    f_row = _font(37)
    f_foot = _font(26)

    d.text(DATE_POS, date_str, font=f_date, fill=WHITE)

    for i, r in enumerate(rows[:MAX_ROWS]):
        y = int(ROW_Y0 + i * ROW_PITCH)
        pct = r["pct"]
        win = pct >= 0
        pct_col = GREEN_PCT if win else RED_PCT
        pct_txt = f"{'+' if win else '−'}{abs(pct):.0f}%"

        d.text((COL_ANALYST, y), r["analyst"], font=f_row, fill=GREEN_TEXT)
        d.text((COL_CONTRACT, y), r["contract"], font=f_row, fill=WHITE)

        w = d.textlength(pct_txt, font=f_row)
        d.text((COL_PCT_RIGHT - w, y), pct_txt, font=f_row, fill=pct_col)

        _draw_leaf(d, LEAF_X, y + 2, GREEN_LEAF if win else RED_LEAF, win)

    d.text(FOOTER_POS, footer, font=f_foot, fill=GREY_FOOT)

    img.save(out_path, "PNG")
    return out_path


def _is_win(t: dict) -> bool | None:
    """
    True win, False loss, None if genuinely unknown.

    A trade can be a known loss with no computable percentage — called but
    never priced, or expired with no entry on record. Those carry
    pct=None and result="red", and they must still reach the tally.
    """
    pct = t.get("pct")
    if isinstance(pct, (int, float)):
        return pct >= 0
    result = (t.get("result") or "").strip().lower()
    if result in ("red", "loss", "loser"):
        return False
    if result in ("green", "win", "winner"):
        return True
    return None


def build_footer(all_trades: list[dict]) -> str:
    """
    Win/loss tally per analyst across the WHOLE day, even though only the
    top rows are displayed. Counts every closed position exactly once —
    a trade is a win or a loss, never both, and never its own third
    category. Trades with a known direction but no number still count.
    """
    tally = {}
    for t in all_trades:
        win = _is_win(t)
        if win is None:
            continue
        a = t["analyst"]
        w, l = tally.get(a, (0, 0))
        tally[a] = (w + 1, l) if win else (w, l + 1)

    order = sorted(tally.items(), key=lambda kv: -(kv[1][0] + kv[1][1]))
    parts = [f"{a} {w}W / {l}R" for a, (w, l) in order]
    parts.append("best fills shown")
    return "  ·  ".join(parts)


def select_rows(trades: list[dict], max_rows: int = MAX_ROWS,
                max_losers: int = 3) -> list[dict]:
    """
    Pick which trades appear on the card.

    Only trades with a real number can be drawn as a row — a trade with no
    computable percentage has nothing to put in the percent column. Those
    still reach the W/R footer via build_footer, so they are counted even
    though they are not pictured.

    Taking the top N by percentage would show only winners on any day with
    more than N trades: losses sort to the bottom and get cut. So losers
    get reserved seats, and the worst ones, not the mildest.
    """
    numeric = [t for t in trades if isinstance(t.get("pct"), (int, float))]

    if len(numeric) <= max_rows:
        return sorted(numeric, key=lambda t: -t["pct"])

    ranked = sorted(range(len(numeric)), key=lambda i: -numeric[i]["pct"])
    loser_idx = [i for i in ranked if numeric[i]["pct"] < 0]

    keep_losers = loser_idx[-max_losers:] if loser_idx else []
    room = max_rows - len(keep_losers)
    keep = [i for i in ranked if i not in keep_losers][:room] + keep_losers

    return [numeric[i] for i in sorted(keep, key=lambda i: -numeric[i]["pct"])]
