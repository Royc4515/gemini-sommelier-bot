# CLAUDE.md - Gemini Sommelier Bot

## What this is
A single-user Hebrew Telegram bot that acts as Roy's personal sommelier: it pairs food with the bottles actually in his Google Sheets wine cellar and lets him add, edit, open/finish and delete bottles by chat, voice or label photo.

## Stack & layout
Python 3.12 (`.python-version`), stdlib + `google-genai` 3.x only (`requirements.txt`). Raw WSGI app on Vercel serverless; no web framework, no pandas (`specs/constitution.md` §1).
- `api/index.py` - Vercel entrypoint (`app`), Telegram webhook, linear router: auth -> callbacks -> voice -> write flows -> bare photo -> commands -> orchestrator -> chat.
- `sommelier_ai.py` - Gemini facade: fallback chain, retry/backoff, per-task call shapes. Prompts in `sommelier_prompts.py`, defensive parsers in `sommelier_parsing.py`.
- `orchestrator.py` - free-text intent router (set_status / delete / add / edit / chat).
- `addwine.py`, `editwine.py`, `statuswine.py`, `deletewine.py` - stateful write flows; `cellar_picker.py` shared bottle picker.
- `cellar.py` (facade), `cellar_model.py` (A-N column model), `cellar_fill.py` (`key: value` parser), `apps_script_client.py` (the one HTTP/secret transport).
- `request_reads.py` - request-scoped snapshot (spec 009): each update makes ONE Apps Script read (`action=bundle`: flow states, memory, cellar list) via `cellar.prefetch_reads`; `get_state` / `list_wines` / `ChatMemory._fetch_document` wait on it instead of calling Apps Script. Retried once; on final failure everything degrades (no flow, memory unavailable, []), never per-reader re-reads. An old script (no `bundle` marker) falls back to the per-item reads.
- `smoke_runner.py` - automated live smoke test (spec 008), served at `/api/smoke` by the same app (`api/index.py` dispatches by path): runs 8 fixed cases through the real webhook in-process as chat `smoke`, Telegram captured by `dry_run.py`, verdict sent to the owner. Fixture in `smoke_fixtures/`.
- `wine_inventory.py` - the inventory text for the model, built from `CellarBackend.read_wines()` (the bundle; spec 011). There is no CSV read anymore. `chat_memory.py` - 2-layer memory (30 active messages + summary, stored history capped at 40,000 chars for the 50,000-char Sheets cell).
- `bot_profile.py` - author credit and the Telegram profile texts (description / short description, he + en), pushed on `/start` and by `set_commands.py`. The credit appears ONLY in `/start`, `/help`, `/about` and the profile, never in sommelier answers (`tests/test_bot_profile.py` pins it).
- `apps_script.js` - Google Apps Script Web App that performs every sheet write and holds flow state. Deployed by hand, not by Vercel.
- `specs/` - spec-driven workflow: `constitution.md`, one folder per feature (spec/plan/tasks).
- `tests/` - unittest suite with full API mocking. `selftest_overhaul.py` - no-network architecture smoke check.

## Commands
- Install: `pip install -r requirements.txt` (verified, in a venv).
- Unit tests: `python -m unittest discover -s tests` (verified 2026-12-03: 313 tests OK on Python 3.13 with the SDK stubbed, as the suites do; CI uses 3.12 with google-genai installed).
- Smoke: `python selftest_overhaul.py` (verified: 21 passed). CI runs both on push/PR to `main` (`.github/workflows/tests.yml`).
- Live Apps Script contract check: `SHEETS_MEMORY_URL=... SHEETS_SECRET=... python smoke_editwine.py [--write-test]` (unverified; hits the real sheet).
- Register the `/` menu and profile texts after changing them: `TELEGRAM_BOT_TOKEN=... python set_commands.py` (unverified), or just send `/start`, which pushes both.
- Deploy: Vercel from the repo (`vercel.json`, routes `/api/webhook` and `/api/smoke` -> `api/index.py`, `maxDuration` 300, the Hobby + Fluid max, needed by the smoke run). No build step. The project uses Vercel's `python` preset: the one `app` in `api/index.py` serves every path, so a second file under `api/` never becomes its own function. Add endpoints by dispatching inside `application`.
- Live smoke: `curl -H "Authorization: Bearer $CRON_SECRET" https://<prod>/api/smoke?source=deploy` (runs real Gemini/Apps Script, about 11 model calls; never writes the cellar). Runs only after a change (owner's rule): run `?source=deploy` yourself after every production deploy and after any `apps_script.js` redeploy. A daily Vercel Cron check (`0 6 * * *` UTC) runs it only if the live `VERCEL_DEPLOYMENT_ID` has no finished run on record (KV key `smoke:tested_deployment`), so a day with no change sends nothing.
- Env vars: see README "Environment Variables". Required: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_SECRET_TOKEN`, `GEMINI_API_KEY`, `SHEETS_MEMORY_URL`, `SHEETS_SECRET` (`WINE_CSV_URL` is unused since spec 011); `CRON_SECRET` for `/api/smoke` (fails closed without it).

## Conventions (Roy's standing rules)
- Comments explain WHY, not what.
- Flag counterintuitive, load-bearing or past-bug-hiding lines with `# don't touch / <reason>` (`// don't touch / <reason>` in `apps_script.js`).
- Edge cases and input validation are priorities; prefer clean OOP, good naming, reuse (e.g. the chat path lives once, in `chat_flow.py`).
- No em dashes in any user-facing text or docs; use a plain hyphen.
- Secrets only via environment variables, never committed.
- Follow `specs/constitution.md`: spec -> plan -> tasks -> implement; update the spec before the code diverges.

## Model fallback chain (load-bearing - repo-specific rule)
Order, in `SommelierAI.FALLBACK_MODELS` (`sommelier_ai.py`):
1. `gemini-3.5-flash-lite` (primary) 2. `gemini-3.1-flash-lite` 3. `gemma-4-31b-it` (text-only here) 4. `gemini-3.8-flash` (last resort).
Failure behavior (`_call_with_retry`, `_is_transient`):
- 500/503/504, "overloaded", timeouts: retry the SAME model up to 3 attempts, sleeping 1s then 2s.
- 429 / quota, 404 / not found, 400 and anything else: skip straight to the next model, no retry. The SDK's integer `.code` wins over message text.
- All models fail: raise `RuntimeError("All fallback models exhausted...")`. Callers must catch it: `chat_flow.answer_chat` sends a Hebrew error reply; `parse_request` degrades to a `chat` intent. Never let it crash the webhook (constitution §4, §5).
- Timeouts are retried by exception class name (`*Timeout*` / `TimeoutError`) as well as message text, because the SDK's transport is `httpx2` since google-genai 3.0 and a timeout can stringify to "".
- Voice (`transcribe_audio`) and photos (`analyze_wine_photo`) filter out `gemma*`; `_generate_json` drops JSON mode for `gemma*`.
- The client pins `api_version="v1beta"` (`SommelierAI._API_VERSION`). google-genai 3.0 defaults to `v1`; moving off `v1beta` needs a live check of every chain model, Gemma, JSON mode and `system_instruction` first, since an unsupported field on `v1` is a 400 that skips the model silently.
- Codes last checked against Google's published model list on 2026-11-11 (docs only, no live call): all four are current. `gemini-3.6-flash` and `gemini-4-argon` also exist; neither is in the chain (3.8 Flash supersedes 3.6; Argon has no free tier).
Changing the order, codes, retry counts or error classification requires a test in `tests/test_sommelier_ai.py` or a manual verification note in the PR (which model codes were live-checked and how). A wrong model code 404s and silently burns a hop; `test_fallback_models_are_current_api_codes` pins the primary.

## Gotchas
- Latency budget: worst case per chain is 4 models x 3 attempts plus 3s of sleep per model, and a free-text message runs two chains at once (orchestrator `parse_request` alongside the drafted `ask`, spec 007), after reads bounded by the 15 s Apps Script timeout. Keep the sum well under 120 s (the spec 007 budget; `maxDuration` is 300 only so the smoke run fits) when adding retries or models; the TIMING log line (`timing.py`) shows where a slow request spent its time.
- Never write sheet columns O/P/Q; the status column is found by header name (`סטטוס חדש`), not position (`README.md`, constitution §3).
- Edit/status/delete use a shifted-row identity guard (original `יקב`/`שם היין`); keep it on any new write path.
- `apps_script.js` changes do nothing until pasted into the bound script and the EXISTING Web App version is redeployed (keeps the URL).
- `apps_script.js` `_authorized` fails OPEN when `BOT_SECRET` is unset; `SHEETS_SECRET` and `BOT_SECRET` must both be set.
- The webhook fails CLOSED if `TELEGRAM_SECRET_TOKEN` is unset (401). If `ALLOWED_USER_ID` is unset the bot answers anyone.
- The smoke chat (`smoke`) passes the `ALLOWED_USER_ID` gate only via `dry_run.allows`, i.e. only while the in-process runner holds a capture ContextVar. Never let an HTTP input set that ContextVar.
- `ChatMemory.get_context` only reads: it returns a `MemoryContext` (or None when memory couldn't be read). An expired session comes back with `expired=True` and its messages still in `history`; `save_turn(context=...)` folds them into the summary AFTER the reply, in one write (spec 011). Never summarise or write before the reply. `save_turn(context=None)` re-reads and SKIPS the write if that fails too: never save a turn over an unread history, it erases the conversation and its summary (spec 009 AC 9).
- Apps Script answers failures as HTTP 200 `{"error": ...}`. Every write must go through `apps_script_client.check_reply` (cellar writes check `status` themselves); an unchecked write fails silently.
- Every invocation is a cold start; flow state lives in the Apps Script KV store keyed by chat_id, never in module globals.
- `tests/test_addwine.py` imports `_parse_wine_json` from `sommelier_ai`; keep that re-export.
- `build_plan` is the original prompt and is stale (gemini-2.5-flash, `api/webhook.py`, BaseHTTPRequestHandler). Trust the code and `specs/`.
- `specs/README.md`: 005 (/delete) and most of 006 (orchestrator action phrases, voice) still need a MANUAL live check; the automated smoke cannot cover them (no cellar writes, no action phrases). 009 runs on the legacy read path until `apps_script.js` is redeployed: a TIMING line with `as:get:bundle` plus per-item `as:get:*` reads means the live script has no `bundle` action.
- Auto-deploy can silently stop: Vercel made no deployment at all (production or preview) from 2026-11-12 until a manual production deploy of #27 (`62fa896`) on 2026-12-03, though `vercel.json` has no ignore step and CI stayed green. After a merge to `main`, confirm production is on the merged SHA (Vercel MCP `list_deployments`, `target=production`) before assuming it shipped; if not, check Vercel -> Project Settings -> Git and deploy by hand. Root cause still unknown; it had recovered by the same day (the #28 push built a preview on its own), so expect it to be intermittent.
- The cellar spreadsheet ID is hardcoded as a default in `cellar.py` and `apps_script.js`; override via `CELLAR_FILE_ID`.
