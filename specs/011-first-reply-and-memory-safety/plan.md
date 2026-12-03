# Plan - Feature 011 Faster first reply, no silent memory loss, one cellar source

**Status:** approved (owner, 2026-12-03: "מאשר את התוכנית")
**Spec:** ./spec.md

> **As built (2026-12-03):** the reply check is a module function,
> `apps_script_client.check_reply(reply, ok, action)`, wrapped around
> `post_json`, not a `post_checked` client method. That way every transport and
> test double only needs `post_json`. Behavior is as planned.

## Approach
Python only; `apps_script.js` is unchanged. Three independent parts, one PR.

### A. The session summary moves after the reply
Today `ChatMemory.get_context` notices an expired session and, inline:
1. summarises it;
2. writes the cleared history and the new summary;
3. returns the empty history and the new summary.

The answer model waits for all three steps.

The plan splits *reading* from *folding*:
- `get_context` only reads. It returns a small `MemoryContext` value:
  `history`, `summary` and `expired`. On an expired session, `history` is
  the expired messages (decision 1) and `expired` is True. No model call and
  no write.
- `ChatDraft._ask` passes `history` and `summary` to the model as today. On an
  expired session the model therefore sees the old messages as earlier turns,
  plus the existing summary.
- `ChatDraft.deliver` sends the reply and then calls
  `save_turn(chat_id, user, bot, context)`. If `context.expired`, `save_turn`:
  1. folds the expired messages into the summary (summarise, then compress
     past 600 words; same prompts as today);
  2. starts a fresh history with just the new turn;
  3. writes once.

  If not expired, it appends the turn as today.
- If the context could not be read (`None`), `save_turn` re-reads (as spec 009
  AC 9 requires today), builds a `MemoryContext` from that read with the same
  helper, and continues. If the re-read fails, nothing is written.
- A dropped draft never calls `deliver`, so nothing is folded or written
  (AC 6).

### B. Checked writes and a size cap
- `AppsScriptClient.post_checked(payload, ok)` posts and raises
  `AppsScriptError` unless the reply's `status` is in `ok`. A non-JSON reply
  or a network error raises as it does today. The error message comes from
  the reply's `error` field and is redacted (the existing `redact`). It never
  includes the payload.
- Memory writes (`_write_document`) use `post_checked(ok=("success",))`. The
  callers (`save_turn`, `clear`) catch it and log one line:
  `ERROR: memory <save|clear> failed: <AppsScriptError text>`. The snapshot is
  updated only after the write returns, which is already the order.
- Flow-state writes (`set_state`, `clear_state`) use
  `post_checked(ok=("success", "cleared"))`, because `_stateSet` answers
  `cleared` for a clear. They raise to the flow, where the existing handler in
  `api/index.py` sends "⚠️ שגיאה בעיבוד הבקשה. נסה שוב." (AC 8).
- `_cap_history(history)` is a pure function run before every memory write:
  1. drop the oldest exchange (2 messages) while the history has more than 30
     messages or its JSON is over 40,000 characters;
  2. if the single newest exchange is still over the limit, cut its model
     text from the end until it fits.

  The size is measured the way Apps Script stores it: `json.dumps` with
  `ensure_ascii=False` and `separators=(",", ":")`, matching `JSON.stringify`.

### C. Inventory from `CellarBackend`
- `CellarBackend.read_wines() -> list | None` is the new primitive: None means
  "could not be read". `list_wines()` becomes `read_wines() or []`, so every
  existing caller (flows, pickers, orchestrator) keeps its `[]` contract.
- `request_reads` gains `fail_wines()` / `wines_failed()`. A failed bundle, or
  a failed `wines` part of a bundle, marks the list failed as well as storing
  `[]`. `read_wines` turns that into None. A cellar write still drops the list
  (spec 009), and a fresh read clears the failed mark.
- `wine_inventory.py` keeps `WineInventory().get_formatted_inventory()` as its
  public entry point (the chat path and the bare-photo path call it). It is
  rebuilt on `read_wines()`:
  - a pure `format_inventory(wines)` skips rows with a blank winery or wine
    name, or a status of `Finished`;
  - it prints the same fields and labels as today: vintage (D), grapes (E),
    status, purpose (K) and `המלצת פתיחה` (M);
  - an empty list gives "המלאי ריק כרגע." (as today);
  - None gives `INVENTORY_UNAVAILABLE`, a short English note to the model
    saying the inventory could not be loaded and not to treat the cellar as
    empty.
- The CSV code (`fetch_inventory`, `parse_inventory`, `WINE_CSV_URL`, the
  `csv` TIMING stage) is deleted.

## Files touched
| File | Change |
|------|--------|
| `chat_memory.py` | `MemoryContext`; `get_context` reads only; `save_turn(..., context)` folds an expired session and writes once; `_fold_session` (summarise + compress, no write) replaces `_handle_session_expiry`; `_cap_history`; checked writes with one-line logs |
| `chat_flow.py` | `ChatDraft` passes `MemoryContext` through `_ask` and `deliver` |
| `apps_script_client.py` | `post_checked` + `AppsScriptError` |
| `cellar.py` | `set_state` / `clear_state` checked; `read_wines`; bundle failure marks the list failed |
| `request_reads.py` | `fail_wines` / `wines_failed`; `store_wines` clears the mark |
| `wine_inventory.py` | rebuilt on `read_wines()`; CSV code removed |
| `api/index.py` | none expected (photo path keeps calling `get_formatted_inventory`) |
| `tests/test_chat_memory.py`, `tests/test_wine_inventory.py`, `tests/test_cellar_prefetch.py`, `tests/test_request_reads.py`, `tests/test_webhook.py` (ChatDraft order and flow-state error cases) | new and updated cases (see the test strategy) |
| `tests/test_webhook.py`, `tests/test_smoke.py`, `tests/test_timing.py`, `selftest_overhaul.py` | `get_context` patches return a `MemoryContext`; CSV env and the CSV timing test removed |
| `README.md`, `CLAUDE.md`, `specs/README.md` | `WINE_CSV_URL` no longer required; read path and memory gotchas updated (constitution §10) |

## Data shapes / contracts
- `MemoryContext(history: list[dict], summary: str, expired: bool)`, a frozen
  dataclass in `chat_memory.py`.
- `save_turn(chat_id, user_msg, bot_msg, context: MemoryContext | None = None)`
  replaces the `history=` / `long_term_summary=` keywords.
- Apps Script replies (unchanged; now checked):
  - memory write: `{"status": "success"}`;
  - state set: `{"status": "success"}`;
  - state clear: `{"status": "cleared"}`;
  - failure: `{"error": "..."}` with HTTP 200.
- Stored memory document: unchanged shape. The history is now capped by size
  as well as by count.

## Acceptance criteria → design
1. `get_context` makes no model call or write; folding moves into `save_turn`,
   which runs after `send_message` in `deliver`.
2. On expiry `MemoryContext.history` holds the expired messages and `_ask`
   passes them as turns.
3. `save_turn` with `expired=True`: `_fold_session`, then
   `[new turn]`, then one `_write_document`.
4. `_fold_session` returns the existing summary if the summary call raises;
   the turn is still saved on a cleared history.
5. A `None` context: re-read, and skip the write if the re-read fails
   (today's guard, kept).
6. Only `deliver` calls `save_turn`; a dropped draft never reaches it.
7. `_write_document` uses `post_checked`; `save_turn` and `clear` log one
   line on failure.
8. `set_state` / `clear_state` use `post_checked`; the raise reaches the
   existing flow error reply.
9. `_cap_history` before every memory write (count, then size, then a cut).
10. `get_formatted_inventory` reads `read_wines()`; no `WINE_CSV_URL`.
11. `format_inventory` keeps today's fields, filters and labels.
12. `read_wines()` None maps to `INVENTORY_UNAVAILABLE`.
13. `forget_wines` (existing) plus the failed mark cleared on a fresh store.
14. On the old script, `read_wines` makes its own `list_wines` read (the
    existing legacy path); docs updated.
15. See the test strategy.
16. One live smoke run after deploy; check the TIMING lines for no `csv`
    stage.

## Risks & mitigations
- **The webhook returns later on the first message of a session.** The
  summary now runs after the reply but before the HTTP response. Telegram
  waits for that response, and the memory write already sits there today.
  The added time is one or two summary calls (about 1-5 s). That is well under
  Telegram's retry threshold and the spec 007 budget, and the user never
  waits on it. The TIMING line shows it after `reply_at`.
- **A wider model context on the first message.** That answer carries up to
  30 extra messages (at most 40,000 characters). This is tiny for the chain's
  context windows, and it is what the model saw while the session was alive.
- **Changing the `get_context` return type.** Every caller and test patch is
  in the files-touched table. A mismatch fails the suite loudly
  (`MemoryContext` vs a tuple), not silently.
- **A stricter flow-state write can surface errors that used to be silent.**
  That is intended (AC 8). It is limited to replies that are not a success,
  so a working script behaves as before.
- **Inventory now depends on the bundle.** Previously the CSV gave a second
  chance when Apps Script failed. Decision 3 accepts this. The model is told
  the inventory is unavailable instead of being misled.

## Constitution check
- **§1:** stdlib only (`dataclasses`, `json`).
- **§2:** `MemoryContext` lives for one request.
- **§3:** the CSV read path is removed; all cellar reads go through
  `CellarBackend`.
- **§4:** `deliver` and `save_turn` never raise out of the request; the flow
  error path is the existing one.
- **§5:** a summary failure degrades to the old summary.
- **§7:** no new user-facing text; `INVENTORY_UNAVAILABLE` is model-facing
  and uses no em dash anyway.
- **§8:** unit tests with fakes before merge; one live smoke after deploy.
- **§10:** docs are updated in the same PR.

## Test & smoke strategy
Unit tests (fakes for Apps Script, Gemini and Telegram):
- **Expired session.** Order of calls: the model `ask` and `send_message`
  happen before any `summarize`. Exactly one memory POST after the reply,
  holding `[new turn]` and the folded summary.
- **Expired session, summary failure.** The old summary is kept and one POST
  is made.
- **Context `None`.** Re-read then save; a failed re-read means no POST.
- **Dropped draft.** No `summarize` and no POST.
- **Memory POST answering `{"error": ...}`.** One logged line, no exception,
  and the snapshot is unchanged.
- **Flow-state POST answering `{"error": ...}`.** The message gets the flow
  error reply.
- **`_cap_history`.**
  - 30-message cap.
  - 40,000-character cap (with Hebrew text, measured unescaped).
  - A single exchange over the limit is cut.
  - Already-small input is unchanged.
- **`format_inventory`.**
  - Fields and labels match today's output.
  - Finished and blank rows are skipped.
  - An empty list gives "המלאי ריק כרגע.".
  - None gives `INVENTORY_UNAVAILABLE`.
- **Bundle with a failed `wines` part.** `read_wines()` returns None while
  `list_wines()` returns `[]`.

Suites: `python -m unittest discover -s tests` and `python selftest_overhaul.py`
green.

Live: after deploy, one `/api/smoke?source=deploy` run (8/8, median no slower
than the last recorded run, no `csv` stage). Then one manual check by the
owner: after an hour idle, the first question is answered without a summary
stage before `reply_at`.
