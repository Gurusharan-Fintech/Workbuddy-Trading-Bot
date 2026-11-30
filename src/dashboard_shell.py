"""Shared dashboard shell: fixed rail, local stylesheet and shared JS.

The shell strips legacy inline styles and scripts, translates visible code words
into plain English, and wraps every generated page in one editorial frame.
"""

from __future__ import annotations

import html
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIVE_SNAPSHOT = ROOT / "results" / "live_snapshot.json"
PORTFOLIO_HISTORY = ROOT / "results" / "portfolio_history.json"

SECTIONS = [
    ("index", "Overview"),
    ("strategy", "Strategy"),
    ("asset_study", "Asset Study"),
    ("backtester_checks", "Checks"),
    ("backtest", "Backtest"),
    ("live", "Live Bot"),
    ("sleeves", "Sleeves"),
    ("trades", "Trading Desk"),
]

PLAIN = [
    (r"\bdip_buy_([A-Za-z]+)\b", r"dip buy \1"),
    (r"\bdip_buy\b", "dip buy"),
    (r"\bmarket_on_open\b", "buy at the next open"),
    (r"\bqueued_for_next_open\b", "Queued for next open"),
    (r"\bbot_log\b", "bot signal"),
    (r"\balpaca_fill\b", "broker fill"),
    (r"\bnever_trade\b", "studied only"),
    (r"\bnever_traded\b", "studied only"),
    (r"\brisk_off\b", "defensive"),
    (r"\brisk_on\b", "healthy"),
]


def _href(slug: str, current: str) -> str:
    if current == "index":
        return "index.html" if slug == "index" else f"sections/{slug}.html"
    return "../index.html" if slug == "index" else f"{slug}.html"


def plain_text(document: str) -> str:
    """Translate visible text nodes only, leaving attributes and data intact."""
    parts = re.split(r"(<[^>]+>)", document)
    for index, part in enumerate(parts):
        if index % 2 == 1 or not part.strip():
            continue
        for pattern, replacement in PLAIN:
            part = re.sub(pattern, replacement, part, flags=re.IGNORECASE)
        parts[index] = part
    return "".join(parts)


def navigation(current: str) -> str:
    links = []
    for slug, label in SECTIONS:
        href = _href(slug, current)
        active = slug == current
        klass = "rail-link active" if active else "rail-link"
        current_attr = ' aria-current="page"' if active else ""
        links.append(
            f'<a class="{klass}" href="{href}"{current_attr}>'
            f'<span>{html.escape(label)}</span></a>'
        )
    return (
        '<aside class="rail">'
        '<a class="rail-brand" href="'
        + ("index.html" if current == "index" else "../index.html")
        + '"><span>The Trading</span><strong>Desk</strong></a>'
        '<nav class="rail-nav" aria-label="Dashboard sections">'
        + "".join(links)
        + "</nav>"
        '<p class="rail-note">Paper account<br>Read-only</p>'
        "</aside>"
    )


def live_snapshot_markup() -> str:
    payload = {
        "ok": False,
        "account": {"equity": 100000.0, "cash": 100000.0, "buying_power": 100000.0},
        "summary": {"pnl_vs_start": 0.0, "daily_change": 0.0},
        "positions": [],
        "portfolio_history": [],
    }
    if PORTFOLIO_HISTORY.exists():
        try:
            payload["portfolio_history"] = json.loads(
                PORTFOLIO_HISTORY.read_text(encoding="utf-8")
            )
        except Exception:
            pass
    if LIVE_SNAPSHOT.exists():
        try:
            payload = json.loads(LIVE_SNAPSHOT.read_text(encoding="utf-8"))
        except Exception:
            pass
    text = json.dumps(payload, separators=(",", ":")).replace("</", "<\\/")
    return f'<script id="live-snapshot" type="application/json">{text}</script>'


def apply(document: str, current: str) -> str:
    prefix = "" if current == "index" else "../"

    document = re.sub(r"<style\b[^>]*>.*?</style>", "", document,
                      flags=re.DOTALL | re.IGNORECASE)
    document = re.sub(
        r'<script\b(?![^>]*type="application/json")[^>]*>.*?</script>',
        "", document, flags=re.DOTALL | re.IGNORECASE,
    )
    document = plain_text(document)

    stylesheet = f'<link rel="stylesheet" href="{prefix}assets/style.css">'
    if stylesheet not in document:
        document = document.replace("</head>", f"{stylesheet}\n</head>", 1)
    page_css = ROOT / "dashboard" / "assets" / "pages" / f"{current}.css"
    if page_css.exists():
        page_stylesheet = f'<link rel="stylesheet" href="{prefix}assets/pages/{current}.css">'
        if page_stylesheet not in document:
            document = document.replace(stylesheet, f"{stylesheet}\n{page_stylesheet}", 1)

    rail = navigation(current)
    if 'class="rail"' not in document:
        document = document.replace(
            "<body>", f'<body data-page="{current}">\n{rail}\n<main class="page">\n', 1
        )
        document = document.replace("</body>", "\n</main>\n</body>", 1)

    snapshot = live_snapshot_markup()
    if 'id="live-snapshot"' not in document:
        document = document.replace("</body>", f"{snapshot}\n</body>", 1)

    script = f'<script src="{prefix}assets/dashboard.js" defer></script>'
    if script not in document:
        document = document.replace("</body>", f"{script}\n</body>", 1)

    return plain_text(document)
