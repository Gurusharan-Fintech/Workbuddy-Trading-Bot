"""Build the strategy page with a decision tree, symmetric strategy map, and dip strips."""

from __future__ import annotations

import html
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import dashboard_shell  # noqa: E402

ACCOUNT = ROOT / "config" / "account.json"
OUTPUT = ROOT / "dashboard" / "sections" / "strategy.html"


def esc(value) -> str:
    return html.escape(str(value))


def decision_tree(engine: str, safe: str) -> str:
    return f"""<svg viewBox="0 0 900 280" class="chart strategy-chart" role="img" aria-label="Strategy decision tree">
  <rect x="40" y="96" width="180" height="58" rx="3" class="node"/>
  <text x="130" y="119" text-anchor="middle" class="node-title">SPY close</text>
  <text x="130" y="138" text-anchor="middle" class="node-sub">versus 200-day line</text>
  <line x1="220" y1="125" x2="300" y2="70" class="link"/>
  <line x1="220" y1="125" x2="300" y2="180" class="link"/>
  <text x="252" y="70" class="edge-label">above</text>
  <text x="252" y="198" class="edge-label">below</text>
  <rect x="300" y="41" width="180" height="58" rx="3" class="node accent"/>
  <text x="390" y="64" text-anchor="middle" class="node-title">healthy</text>
  <text x="390" y="83" text-anchor="middle" class="node-title">{esc(engine)}</text>
  <rect x="300" y="151" width="180" height="58" rx="3" class="node accent"/>
  <text x="390" y="174" text-anchor="middle" class="node-title">defensive</text>
  <text x="390" y="193" text-anchor="middle" class="node-title">{esc(safe)}</text>
  <line x1="480" y1="70" x2="560" y2="125" class="link"/>
  <line x1="480" y1="180" x2="560" y2="125" class="link"/>
  <rect x="560" y="96" width="180" height="58" rx="3" class="node"/>
  <text x="650" y="119" text-anchor="middle" class="node-title">Buy next open</text>
  <text x="650" y="138" text-anchor="middle" class="node-sub">0.05% on each side</text>
  <rect x="780" y="96" width="80" height="58" rx="3" class="node"/>
  <text x="820" y="119" text-anchor="middle" class="node-title">Strategy</text>
  <text x="820" y="138" text-anchor="middle" class="node-sub">100% held</text>
  <line x1="740" y1="125" x2="780" y2="125" class="link"/>
</svg>"""


def mind_map(engine: str, safe: str) -> str:
    return f"""<svg viewBox="0 0 900 280" class="chart strategy-chart" role="img" aria-label="Strategy mind map">
  <rect x="360" y="102" width="180" height="56" rx="3" class="node accent"/>
  <text x="450" y="125" text-anchor="middle" class="node-title">SPY 200-day line</text>
  <text x="450" y="144" text-anchor="middle" class="node-sub">close decides regime</text>
  <line x1="360" y1="118" x2="230" y2="70" class="link"/>
  <line x1="360" y1="142" x2="230" y2="190" class="link"/>
  <rect x="80" y="42" width="150" height="56" rx="3" class="node"/>
  <text x="155" y="65" text-anchor="middle" class="node-title">above</text>
  <text x="155" y="84" text-anchor="middle" class="node-title">{esc(engine)}</text>
  <rect x="80" y="162" width="150" height="56" rx="3" class="node"/>
  <text x="155" y="185" text-anchor="middle" class="node-title">below</text>
  <text x="155" y="204" text-anchor="middle" class="node-title">{esc(safe)}</text>
  <line x1="540" y1="118" x2="670" y2="70" class="link"/>
  <line x1="540" y1="142" x2="670" y2="190" class="link"/>
  <rect x="670" y="42" width="150" height="56" rx="3" class="node"/>
  <text x="745" y="65" text-anchor="middle" class="node-title">healthy</text>
  <text x="745" y="84" text-anchor="middle" class="node-sub">risk on</text>
  <rect x="670" y="162" width="150" height="56" rx="3" class="node"/>
  <text x="745" y="185" text-anchor="middle" class="node-title">defensive</text>
  <text x="745" y="204" text-anchor="middle" class="node-sub">risk off</text>
</svg>"""


def sleeve_strip(ticker: str, size: float, idea: str) -> str:
    return f"""<div class="panel-tight">
  <h3>{esc(ticker)} dip buy</h3>
  <svg viewBox="0 0 360 110" class="chart" role="img" aria-label="{esc(ticker)} dip buy rule">
    <line x1="20" y1="55" x2="340" y2="55" class="baseline"/>
    <circle cx="65" cy="55" r="5" class="point" data-tip="RSI(2) under 10 above the 200-day line"/>
    <circle cx="190" cy="55" r="5" class="point" data-tip="Buy at the next open with {size:.0%} of equity"/>
    <circle cx="315" cy="55" r="5" class="point" data-tip="Exit above the five-day average, after ten sessions, or at the stop"/>
    <text x="65" y="36" text-anchor="middle" class="axis">entry</text>
    <text x="190" y="36" text-anchor="middle" class="axis">size</text>
    <text x="315" y="36" text-anchor="middle" class="axis">exit</text>
  </svg>
  <p class="note">{esc(idea.replace('_',' '))} · {size:.0%} · 8% stop</p>
</div>"""


def main() -> None:
    account = json.loads(ACCOUNT.read_text(encoding="utf-8"))
    engine = account["engine"]
    safe = account["safe"]
    sleeves = "".join(
        sleeve_strip(item["ticker"], item["size"], item["idea"])
        for item in account["account"]["sleeves"] if item.get("enabled", True)
    )

    document = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Strategy</title>
</head>
<body>
<div class="page-head"><div><h1>Strategy</h1>
  <p>The bot holds {esc(engine)} when the market trend is up and moves to {esc(safe)} when it turns down. Two small dip buys can sit alongside that core.</p></div></div>

<section class="section reveal" id="decision">
  <div class="section-title"><h2>Decision tree</h2></div>
  <div class="panel">{decision_tree(engine, safe)}</div>
</section>

<section class="section reveal" id="explanation">
  <div class="section-title"><h2>Strategy map</h2></div>
  <div class="panel">{mind_map(engine, safe)}</div>
</section>

<section class="section reveal" id="dip-buys">
  <div class="section-title"><h2>Dip buys</h2></div>
  <div class="split-even">{sleeves}</div>
</section>
</body>
</html>
"""
    document = dashboard_shell.apply(document, "strategy")
    OUTPUT.write_text(document, encoding="utf-8")
    print(f"strategy: {OUTPUT}; engine {engine}; safe {safe}")


if __name__ == "__main__":
    main()
