# Tasks - Feature 011 Faster first reply, no silent memory loss, one cellar source

**Status:** approved (owner, 2026-12-03: "מאשר את המשימות, תתחיל")
**Plan:** ./plan.md

Ordered, each independently testable. The suite stays green after every task.

- [x] T1. `apps_script_client.py`: `AppsScriptError` and `post_checked(payload,
  ok)`. The error text comes from the reply's `error` field, redacted, and
  never includes the payload. Tests: success, `{"error"}`, a missing status,
  and an unexpected status. Verifies AC 7, 8.
- [x] T2. `cellar.py`: `set_state` / `clear_state` use `post_checked(ok=
  ("success", "cleared"))`. Test: a flow-state write answering `{"error"}`
  reaches the flow error reply in the webhook. Verifies AC 8.
- [x] T3. `request_reads.py` + `cellar.py`:
  - `fail_wines` / `wines_failed`;
  - `store_wines` clears the failed mark;
  - a failed bundle, or a failed `wines` part, marks the list failed;
  - `read_wines()` returns None when the list couldn't be read, and
    `list_wines()` is `read_wines() or []`.

  Tests: bundle failure, a failed part, legacy read failure, and a write
  followed by a fresh read. Verifies AC 12, 13, 14.
- [x] T4. `wine_inventory.py`:
  - a pure `format_inventory(wines)` that keeps today's fields, filters and
    labels;
  - `INVENTORY_UNAVAILABLE`;
  - `get_formatted_inventory()` on `read_wines()`;
  - the CSV code and the `WINE_CSV_URL` reads are deleted.

  Rewrite `tests/test_wine_inventory.py`; drop the CSV timing test and the CSV
  env setup in the tests and `selftest_overhaul.py`. Verifies AC 10, 11, 12.
- [x] T5. `chat_memory.py`:
  - `MemoryContext`;
  - `get_context` reads only (expired messages returned with
    `expired=True`);
  - `_fold_session` (summarise + compress, no write);
  - `_cap_history`;
  - `save_turn(..., context)` folds and writes once, and re-reads on `None`;
  - checked writes with one-line logs in `save_turn` and `clear`.

  Tests: every case under "Expired session", "Context None", the memory
  `{"error"}` case and `_cap_history` in the plan's test strategy. Verifies
  AC 1-5, 7, 9.
- [x] T6. `chat_flow.py`: `ChatDraft` carries the `MemoryContext` from `_ask`
  to `deliver`. Webhook tests:
  - call order (`ask`, `send_message`, then `summarize`, then one memory
    POST);
  - a dropped draft makes no `summarize` and no POST.

  Update every `get_context` patch to return a `MemoryContext`. Verifies
  AC 1, 2, 6.
- [x] T7. Docs (constitution §10):
  - README "Environment Variables" and the read-path note;
  - CLAUDE.md: `wine_inventory.py` line, `WINE_CSV_URL` no longer required,
    the `get_context` / `save_turn` gotcha;
  - `specs/README.md` row 011.

  Verifies AC 14.
- [x] T8. Full suites (`python -m unittest discover -s tests`,
  `python selftest_overhaul.py`), then the PR. Verifies AC 15.
- [ ] T9. After merge and deploy: confirm production is on the merged SHA, run
  one `/api/smoke?source=deploy` (8/8, no `csv` stage), and record it here.
  Owner: one first-message-after-an-hour check. Verifies AC 16.

## Definition of done
- [ ] All acceptance criteria met
- [x] Existing suite green + new logic covered with fakes
- [ ] Live smoke test passed for any external contract
- [ ] Spec/plan updated if reality diverged
