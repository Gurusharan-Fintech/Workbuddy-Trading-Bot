# Trading Bot

Public repository: https://github.com/Gurusharan-Fintech/Workbuddy-Trading-Bot

Live read-only paper dashboard: https://wbapp-xslqsvtgunxbngwmfzmb3a.apps.workbuddy.host/?sharecode=D5TKTKDH6Y
The public dashboard is the full read-only dashboard, built from
`docs/index.html` and `docs/sections/`. It has the same eight pages as the local
dashboard: Overview, Strategy, Asset Study, Checks, Backtest, Live Bot, Sleeves,
and Trading Desk. A scheduled GitHub Action writes `docs/live_data.json` from
the Alpaca paper account every 15 minutes. The browser receives only that
sanitized snapshot. It never receives broker credentials and contains no form,
broker write endpoint, order placement path, or order cancellation path.

Add `ALPACA_API_KEY` and `ALPACA_SECRET_KEY` as GitHub Actions Secrets, then run
the **Update public paper account snapshot** workflow once to start the public
feed. Until the secrets are configured, the dashboard shows the last sanitized
snapshot committed to the repository.

This project builds a QQQ/GLD core strategy with dip-buy sleeves, tests it once
on a locked out-of-sample window, and runs it against an Alpaca paper account.
All rules live in `config/signals.py` and `config/account.json`; the dashboard
layer is read-only and never changes a rule.

## Build stage order

Run these stages in order when rebuilding the system from scratch:

1. `src/data_pipeline.py` — download and cache adjusted daily bars.
2. `src/asset_study.py` — asset labels and correlation data.
3. `src/core_select.py` — select the core engine/safe asset.
4. `src/core_locked_test.py` — run the core locked test once.
5. `src/sleeve_funnel.py` — run Stage 4 sleeve gates.
6. `src/sleeve_locked_test.py` — run the sleeve locked test once.
7. `src/account_select.py` — select the sleeve lineup.
8. `src/account_locked_test.py` — run the full-account locked test once.
9. `src/repick.py --lineups` and `src/repick_backtest.py` — quarterly review lineups.
10. `tests/test_live_bot.py` — live-bot checks.
11. `src/build_all_dashboards.py` — refresh every dashboard and open the index.

Locked tests are intentionally one-shot. Do not rerun stages 4, 6, 8, or the
repick backtest after their result files exist.

## Refresh all dashboards

From the project root:

```bash
.venv/Scripts/python.exe src/build_all_dashboards.py
```

This regenerates the live snapshot and all eight dashboard pages from saved
project files and a read-only Alpaca paper snapshot, then opens
`dashboard/index.html` in the default browser. The Backtest page uses only
frozen historical results; it never touches the paper account. It never places,
cancels, replaces, or modifies an order, position, or config file.

Start at `dashboard/index.html`. The left navigation links to:

- Overview
- Strategy
- Asset Study
- Checks
- Backtest
- Live Bot
- Sleeves
- Trading Desk

## Run the bot manually

Dry run — no orders and no files changed:

```bash
.venv/Scripts/python.exe src/live_bot.py --mode dry --action evening
.venv/Scripts/python.exe src/live_bot.py --mode dry --action morning
```

Real paper run — allowed only inside the configured New York evening window:

```bash
.venv/Scripts/python.exe src/live_bot.py --mode real --action evening
.venv/Scripts/python.exe src/live_bot.py --mode real --action morning
```

Check the broker gate first:

```bash
.venv/Scripts/python.exe src/live_bot.py --action gate
```

Plain-English controls:

```bash
.venv/Scripts/python.exe src/live_bot.py --action control --control "pause the bot"
.venv/Scripts/python.exe src/live_bot.py --action control --control "sell everything"
.venv/Scripts/python.exe src/live_bot.py --action control --control "resume the bot"
```

## Trades and P&L

Open `dashboard/sections/trades.html` or follow the Trading Desk navigation
link. It reads Alpaca orders, fills, and open positions through the local
read-only service. It shows account figures, current orders, every saved trade,
daily realized P&L, and open positions.

For live updates, run `src/run_live_pnl.bat` or wait for the scheduled task.
The batch starts `src/live_pnl_watchdog.py` with `pythonw.exe`. The watchdog
checks `http://127.0.0.1:8765/api` and starts `src/live_pnl_server.py` only
when no process is listening. It uses no console window, so closing a console
cannot terminate the service. `ClaudeTradingBotPnL` starts the watchdog at
logon, and `ClaudeTradingBotPnLWatchdog` repeats the check every five minutes.

The old task launched a console-bound batch file. Windows reported result
`-1073741510` (`0xC000013A`), meaning the console process was terminated. The
no-console launcher removes that failure mode.

The service listens only on `http://127.0.0.1:8765/api`, reads broker data and
quotes only, and never places, cancels, replaces, or modifies an order or
position. Pages poll every 30 seconds. Trading Desk polls every 15 seconds
while the New York market is open and every 30 seconds otherwise; pages use
their embedded static snapshot when the service is absent.

## Weekly human routine

1. Open `dashboard/index.html` and check the account figures.
2. Read Live Bot for the gate, orders, risk limits, and sleeve lifecycle.
3. Read Trading Desk for current positions and P&L.
4. Read Backtest when you need the frozen historical record.
5. Review the weekly report in `reports/review/` when the System Review automation runs.
6. Approve or reject quarterly rotation proposals. Never treat a proposal as executed.
7. Keep the machine awake during the scheduled evening window.

## Windows scheduled tasks

Two Windows tasks make up the scheduler setup:

| Task | Trigger | Purpose |
|---|---|---|
| `ClaudeTradingBotTick` | Every 30 minutes | Runs `src/tick.py --real` from the project root. It checks the New York time, runs the evening or morning routine when due, and sends missed-run alerts. |
| `ClaudeTradingBotPnL` | At logon for the current Windows user | Runs `src/live_pnl_watchdog.py` with `pythonw.exe`. The watchdog starts the read-only service only when no process is listening. |
| `ClaudeTradingBotPnLWatchdog` | Every 5 minutes | Repeats the no-console endpoint check and starts a missing service without creating a duplicate listener. |

All three tasks run as `gurus`. The P&L server must stay running for the live
Trading Desk view to poll `http://127.0.0.1:8765/api`. It reads broker data
only. Keep its terminal or task process running; stop it with Ctrl+C when it
was launched manually. The tick task is unchanged by the P&L setup.

## WorkBuddy automations

| Automation | Status | Schedule | Purpose |
|---|---|---|---|
| Fed Statement Check | ACTIVE | Tuesday–Saturday 06:00 local | Check the newest Fed statement, save a gated call, and alert Telegram. |
| System Review | ACTIVE | Saturday 09:00 local | Weekly/monthly/quarterly reviews, Telegram summaries, and quarterly proposals. |

Automation details are saved in `results/fed_automation.json` and
`results/system_review_automation.json`.

## Rules and secrets

- Never open or print `.env`. Only key presence may be reported.
- Do not edit `config/account.json` or `config/signals.py` from the dashboard layer.
- Rule-change ideas must pass the Stage 4 gates before adoption.
