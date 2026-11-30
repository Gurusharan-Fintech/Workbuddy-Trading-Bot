#!/usr/bin/env python3
"""Prepare and save de-identified Fed statement calls.

This helper never reads config/signals.py, config/account.json, or places orders.
Live calls go to calls/fed; practice calls go to calls/practice.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests
from pandas.tseries.holiday import USFederalHolidayCalendar

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))
import live_bot  # noqa: E402

CALENDAR_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
TMP = ROOT / ".workbuddy-ai" / "skills" / "fed-check" / "tmp" / "statement.json"
MAX_LIVE_AGE = 5


def get(url: str) -> str:
    response = requests.get(url, timeout=30, headers={"User-Agent": "Mozilla/5.0"})
    response.raise_for_status()
    return response.text


def newest_statement() -> tuple[str, str]:
    page = get(CALENDAR_URL)
    links = re.findall(
        r'href="(/newsevents/pressreleases/monetary(\d{8})a\.htm)"', page
    )
    if not links:
        raise RuntimeError("no FOMC statement link found on Federal Reserve calendar")
    path, stamp = max(links, key=lambda item: item[1])
    statement_date = f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:]}"
    return statement_date, "https://www.federalreserve.gov" + path


def statement_text(source_url: str) -> str:
    page = get(source_url)
    page = re.sub(r"(?is)<(script|style).*?</\1>", " ", page)
    text = html.unescape(re.sub(r"(?s)<[^>]+>", " ", page))
    text = re.sub(r"\s+", " ", text).strip()
    release = text.find("For release at")
    if release < 0:
        return text
    end = text.find("For media inquiries", release)
    if end < 0:
        end = len(text)
    return text[release:end]


def trading_days_between(start: str, end: str, inclusive_start: bool = False) -> int:
    start_ts = pd.Timestamp(start)
    end_ts = pd.Timestamp(end)
    if end_ts < start_ts:
        return 0
    first = start_ts if inclusive_start else start_ts + pd.Timedelta(days=1)
    dates = pd.bdate_range(first, end_ts)
    holidays = USFederalHolidayCalendar().holidays(start=first, end=end_ts)
    return int(sum(date not in holidays for date in dates))


def target_dir(mode: str) -> Path:
    return ROOT / "calls" / ("practice" if mode == "practice" else "fed")


def duplicate_reason(mode: str, statement_date: str, source_url: str) -> str | None:
    for path in target_dir(mode).glob("*.json"):
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if saved.get("statement_date") == statement_date or saved.get("source_url") == source_url:
            return str(path.relative_to(ROOT))
    return None


def deidentify(text: str) -> str:
    result = text
    result = re.sub(
        r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+\d{4}\b",
        "[DATE]",
        result,
    )
    result = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", "[DATE]", result)
    result = re.sub(r"\b\d{1,2}/\d{1,2}/\d{2,4}\b", "[DATE]", result)
    result = re.sub(r"\b\d{1,2}:\d{2}\s*[ap]\.m\.\s*[A-Z]{2,4}\b", "[TIME]", result)
    result = re.sub(r"\b[\w.+-]+@[\w.-]+\.\w+\b", "[CONTACT]", result)
    result = re.sub(r"\b\d{3}-\d{3}-\d{4}\b", "[CONTACT]", result)
    result = re.sub(r"https?://\S+", "[URL]", result)

    names = []
    match = re.search(r"Voting against[^.]*?\bwere\s+(.*?),\s+who", result)
    if match:
        names = [part.strip() for part in re.split(r"\s+and\s+", match.group(1)) if part.strip()]
    for name in names:
        result = result.replace(name, "[NAME]")

    for phrase, token in (
        ("Federal Open Market Committee", "[POLICY_BODY]"),
        ("Federal Reserve", "[CENTRAL_BANK]"),
        ("FOMC", "[POLICY_BODY]"),
        ("Committee", "[POLICY_BODY]"),
    ):
        result = re.sub(rf"\b{re.escape(phrase)}\b", token, result)
    return re.sub(r"\[NAME\](?:\s*,\s*\[NAME\])+", "[NAME]", result)


def prepare(mode: str) -> dict:
    statement_date, source_url = newest_statement()
    text = statement_text(source_url)
    saved_at = datetime.now(ZoneInfo("America/New_York")).isoformat()
    age = trading_days_between(statement_date, str(pd.Timestamp(saved_at).date()))
    duplicate = duplicate_reason(mode, statement_date, source_url)
    stop_reason = None
    if duplicate:
        stop_reason = f"call already saved for this statement: {duplicate}"
    elif mode != "practice" and age > MAX_LIVE_AGE:
        stop_reason = f"statement is {age} trading days old; limit is {MAX_LIVE_AGE}"

    payload = {
        "status": "stop" if stop_reason else "ready",
        "stop_reason": stop_reason,
        "mode": mode,
        "statement_date": statement_date,
        "saved_at": saved_at,
        "source_url": source_url,
        "trading_days_old": age,
        "target_dir": str(target_dir(mode).relative_to(ROOT)),
        "sanitized_text": deidentify(text),
    }
    TMP.parent.mkdir(parents=True, exist_ok=True)
    TMP.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in payload.items() if key != "sanitized_text"}, indent=2))
    return payload


def next_trading_days(days: int) -> list[str]:
    start = pd.Timestamp.now(tz=ZoneInfo("America/New_York")).date()
    dates = []
    cursor = pd.Timestamp(start)
    holidays = USFederalHolidayCalendar().holidays(
        start=start, end=start + pd.Timedelta(days=30)
    )
    while len(dates) < days:
        cursor += pd.Timedelta(days=1)
        if cursor.weekday() < 5 and cursor not in holidays:
            dates.append(str(cursor.date()))
    return dates


def save(call_file: str) -> dict:
    helper = json.loads(Path(call_file).read_text(encoding="utf-8"))
    prepared = json.loads(TMP.read_text(encoding="utf-8"))
    if prepared["status"] != "ready":
        raise RuntimeError(f"prepared run is stopped: {prepared['stop_reason']}")
    action = helper.get("action")
    if action not in {"set_regime", "flatten_sleeves"}:
        raise ValueError("action must be set_regime or flatten_sleeves")
    if action == "set_regime" and helper.get("value") not in {"risk_on", "risk_off"}:
        raise ValueError("set_regime value must be risk_on or risk_off")
    days = int(helper.get("days", 0))
    if days < 1 or days > 5:
        raise ValueError("days must be between 1 and 5")
    reason = " ".join(str(helper.get("reason", "")).split())
    if not reason:
        raise ValueError("reason must not be empty")

    mode = prepared["mode"]
    duplicate = duplicate_reason(mode, prepared["statement_date"], prepared["source_url"])
    if duplicate:
        raise RuntimeError(f"duplicate call for this statement: {duplicate}")

    record = {
        "statement_date": prepared["statement_date"],
        "saved_at": prepared["saved_at"],
        "action": action,
        "days": days,
        "reason": reason,
        "model": helper.get("model", "fresh-helper"),
        "source_url": prepared["source_url"],
        "covered_dates": next_trading_days(days),
    }
    if action == "set_regime":
        record["value"] = helper["value"]
    destination = target_dir(mode)
    destination.mkdir(parents=True, exist_ok=True)
    filename = f"{record['statement_date']}-{action}-{datetime.now().strftime('%H%M%S')}.json"
    path = destination / filename
    path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")

    prefix = "practice " if mode == "practice" else ""
    message = (
        f"{prefix}FED CALL SAVED\n"
        f"Statement: {record['statement_date']}\n"
        f"Action: {record['action']} {record.get('value', '')}\n"
        f"Days: {record['days']}\n"
        f"Reason: {record['reason']}\n"
        f"Source: {record['source_url']}"
    )
    delivery = live_bot.telegram_alert(message)
    print(json.dumps({"call": str(path.relative_to(ROOT)), "record": record, "telegram": delivery}, indent=2))
    return record


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["prepare", "save"])
    parser.add_argument("--mode", choices=["live", "practice"], default="live")
    parser.add_argument("--call-file", default=None)
    args = parser.parse_args()
    if args.command == "prepare":
        prepare(args.mode)
    else:
        if not args.call_file:
            parser.error("--call-file is required for save")
        save(args.call_file)


if __name__ == "__main__":
    main()
