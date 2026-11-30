---
name: fed-check
description: Checks the Federal Reserve website for the newest FOMC statement, de-identifies it, obtains one fresh helper call, saves the call, and alerts Telegram. Use for scheduled or manual Fed statement checks, including practice mode.
agent_created: true
---

# Fed Check

## Purpose

Produce at most one saved Fed/AI call for the newest FOMC statement. The layer
is informational: it never edits trading rules and never places orders.

## Hard boundaries

- Never open, print, log, or summarize `.env` or any secret in it.
- Never modify `config/signals.py`, `config/account.json`, or any rule file.
- Never place, cancel, or query an order for this skill.
- Send only one call per statement. Respect duplicate and age stops.

## Workflow

### 1. Prepare

Run from the project root:

```bash
.venv/Scripts/python.exe .workbuddy-ai/skills/fed-check/scripts/fed_check.py prepare --mode live
```

Use `--mode practice` only when explicitly requested. The command fetches the
Federal Reserve calendar, selects the newest statement, counts trading days,
checks the destination directory for an existing call, de-identifies the
statement text, and writes `.workbuddy-ai/skills/fed-check/tmp/statement.json`.

If the printed `status` is `stop`, stop immediately. Report the `stop_reason`.
Do not launch a helper, do not save a call, and do not message Telegram.

In `live` mode, statements older than five trading days stop the workflow.
In `practice` mode, age is ignored, but an existing practice call for the same
statement still stops the workflow.

### 2. Obtain one fresh call

Read only the `sanitized_text` field from
`.workbuddy-ai/skills/fed-check/tmp/statement.json`. The dates, personal names,
institution names, contacts, and URLs are already masked.

Launch one fresh general-purpose helper with no prior conversation context.
Give it only the prompt in `references/call-contract.md` and the sanitized text.
The helper must return exactly one JSON object. Save that object to
`.workbuddy-ai/skills/fed-check/tmp/call.json`. If the helper returns invalid
or multiple calls, ask the same fresh helper once to return a single valid
object; never merge or invent calls.

### 3. Save and alert

Run:

```bash
.venv/Scripts/python.exe .workbuddy-ai/skills/fed-check/scripts/fed_check.py save --mode live --call-file .workbuddy-ai/skills/fed-check/tmp/call.json
```

Use the same mode as in preparation. The script validates the helper call,
adds statement date, save time, number of days, reason, model, source URL, and
covered trading dates, writes the call to `calls/fed` or `calls/practice`, and
sends a Telegram message. Practice messages are prefixed with `practice`.

Report the saved path, the call fields, and the one-line reason. Finish by
running the project fingerprint helper and printing its fingerprint line.

## Resources

- `scripts/fed_check.py` performs fetch, duplicate check, age check,
  de-identification, validation, saving, and Telegram delivery.
- `references/call-contract.md` contains the exact fresh-helper prompt and
  allowed call schema.
