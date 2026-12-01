# SWITCHBACK house rules

## My settings
- Strategy name: SWITCHBACK.
These are the lines to change for a different market. Every prompt reads them from here.
- Bar size: daily. A "day" in these rules means one bar, so with hourly bars the 200-day line is the 200-bar line.
- Data: from 2020-07-01 through 2026-10-23, from Yahoo Finance through the yfinance library, adjusted for splits and dividends. yfinance treats the end date as exclusive, so pass the day after.
- Training: 2022-01-03 to 2024-12-31. locked test: 2025-01-02 to 2026-10-23.
- Study tickers: SPY QQQ IWM DIA XLK XLF XLE XLV XLY XLI XLP XLU XLB XLRE TLT IEF SHY BIL GLD SLV USO DBC BTC-USD.
- Market ticker: SPY. Its uptrend and downtrend days stand for the whole market.
- Engine candidates: SPY QQQ IWM DIA.
- Safe candidates: BIL SHY IEF TLT GLD.
- Cash ticker: BIL. Idle money sits in it, and every safe candidate has to beat it.
- Studied but never traded: BTC-USD.
- Sleeve tickers: every study ticker except the cash ticker and the ones never traded.
- Cost: 0.05% of the traded value on every buy and every sell.
- Starting money: $100,000.
- Live size buffer: 5%. Live orders are sized on 95% of min(equity, $100,000) so a gap-up open cannot push the fill above the account ceiling.

## Operating rules
- Never open, print, echo, log, or summarize the .env file or any secret in it. Only report whether each key is present (True/False).
- Create .env.example with ALPACA_API_KEY, ALPACA_SECRET_KEY, ALPACA_PAPER=true, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID. Create .gitignore ignoring .env, .venv, __pycache__, and generated caches. Do not create a real .env.
- All prices come from yfinance with auto_adjust=True; always add one day to the requested end date because yfinance end dates are exclusive.
- Backtest convention: decide at bar close, fill at the next bar's open. Costs are 0.05% of traded value on every buy and every sell.
- Core rules and sleeve rules live in one shared signals file (config/signals.py) that both the backtester and the live bot read. Never duplicate rule logic.
- Sleeves may be bought on margin; the core stays fully invested without leverage.
- The locked test (2025-01-02 to 2026-10-23) is run ONCE per finished idea, never re-run after seeing its result.
- Every prompt ends with a verification artifact: a table, chart, or test-run summary.
- Print a fingerprint line at the end of every run (a hash of the settings block plus key outputs) so runs can be compared.
