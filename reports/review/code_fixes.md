# Code fixes

Only add an entry when the bot crashed or failed to follow an existing rule.
A code fix may repair behavior, but it may never alter a trading rule.

Format:

## YYYY-MM-DD

- What went wrong:
- Plain-English fix:
- Tests rerun:

## 2026-11-28

- What went wrong: the weekly review stopped before rebuilding the paper-versus-backtest page because the helper called a dashboard builder that did not exist. A second problem made the weekly error count wrong, because the log scan counted ordinary JSON words such as "alert: null" and "hard_stop: false" as errors. The bot itself did not crash, and no trading rule was broken.
- Plain-English fix: added the missing dashboard builder, which reads the saved replay result and writes the paper-versus-backtest page. Changed the log scan to read only this week's saved bot runs and count real failures, such as a failed step, an abort, or an alert. No config file, trading rule, sleeve status, or broker order was touched.
- Tests rerun: `.venv/Scripts/python.exe tests/test_live_bot.py`, all checks passed, including the simulated tick failure alert test.
