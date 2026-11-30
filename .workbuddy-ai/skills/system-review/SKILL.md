---
name: system-review
description: Runs the scheduled weekly, monthly, and quarterly trading-bot reviews from saved project evidence. Use for Saturday system review, sleeve lifecycle review, quarterly repick proposals, and rule-change governance.
agent_created: true
---

# System Review

## Purpose

Review the live bot without changing trading rules. Produce one weekly report,
one monthly sleeve report, and one quarterly repick proposal. Each report is
tracked so the same period is never reviewed twice.

## Non-negotiable boundaries

- Never read, print, echo, log, or summarize `.env` or any secret in it.
- Never edit `config/signals.py`, `config/account.json`, `config/lifecycle.json`,
  or `config/removal_reasons.json` from this skill.
- Never remove a sleeve for a bad week or bad month.
- Never execute a rotation command. Quarterly output is a proposal only.
- Rule-change ideas belong at the end of each report and must pass the Stage 4
  gates before adoption.
- A code fix is allowed only when the bot crashed or failed to follow an
  existing rule. Record the fix in plain English in
  `reports/review/code_fixes.md` and rerun `tests/test_live_bot.py`.

## Run the reports

Use the project `.venv` Python from `C:\Users\gurus\OneDrive\Documents\HKUST\Trading Bot`.

```bash
.venv/Scripts/python.exe .workbuddy-ai/skills/system-review/scripts/system_review.py all
```

Individual parts:

```bash
.venv/Scripts/python.exe .workbuddy-ai/skills/system-review/scripts/system_review.py weekly
.venv/Scripts/python.exe .workbuddy-ai/skills/system-review/scripts/system_review.py monthly
.venv/Scripts/python.exe .workbuddy-ai/skills/system-review/scripts/system_review.py quarterly
```

Add `--as-of YYYY-MM-DD` when reviewing a specific Saturday. Add `--dry-run`
to inspect reports without Telegram, tracker updates, paper-comparison rerun,
or repick execution. The helper sends only the first three report lines to
Telegram and records delivery in its returned JSON.

## Weekly review

The helper reads bot logs, the lifecycle change log, scheduler evidence and
Task Scheduler status, saved Fed calls, and the week's Alpaca fills. It reruns
`src/paper_replay.py` and rebuilds `dashboard/sections/paper_vs_backtest.html`.
The report covers account action, gaps by group, errors and warnings, missed
runs, whether Fed calls were used, and each sleeve's distance from its kill
line.

If any required input is absent, write a WAITING report, leave the period
uncompleted in `reports/review/tracker.json`, and retry next Saturday.

## Monthly review

For each live sleeve, compare its live trades with its own saved test: trade
frequency, win rate, average trade, and drawdown against its kill line. Assign
one of `keep`, `watch`, `review`, or `out` using the lifecycle rules. A bad
month can change status to `watch` or `review`; it cannot remove the sleeve.

## Quarterly review

Run the repick routine as of the last trading day of the completed quarter,
compare its picks with the live sleeves, and run the rotate checks in dry-run
mode. When a check passes, write the exact `src/lifecycle.py rotate --real`
command into the proposal. Send the proposal to Telegram and wait. Never run
that command from this skill.

## Tracking and missing data

`reports/review/tracker.json` records completed and waiting periods for each
part. A completed period is skipped on later Saturdays. A waiting period is
retried on the next Saturday. Reports live under `reports/review/`.

## Code fixes and rule ideas

When a crash or rule-following failure is found, fix only the implementation,
append a plain-English entry to `reports/review/code_fixes.md`, and rerun:

```bash
.venv/Scripts/python.exe tests/test_live_bot.py
```

Append any rule-change idea to `reports/review/rule_change_ideas.md` and repeat
it at the end of the report. Mark it clearly as not adopted until it passes
the Stage 4 gates.

## Resources

- `scripts/system_review.py` generates weekly, monthly, and quarterly reports,
  sends the first three lines to Telegram, and tracks completed periods.
- `reports/review/tracker.json` stores review state.
- `reports/review/code_fixes.md` stores plain-English implementation fixes.
- `reports/review/rule_change_ideas.md` stores ungated rule ideas.
