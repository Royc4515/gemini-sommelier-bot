# Feature 011 - Faster first reply, no silent memory loss, one cellar source

**Status:** approved (owner, 2026-12-03: "מאשר את 011", with the three
recommended decisions)
**Author/date:** Claude / 2026-12-03

## Why
The 2026-12-03 project review found three problems that the earlier specs did
not cover. Each one makes the bot slower, or makes it lose data without anyone
noticing.

1. **The first message of a session waits for bookkeeping.** When more than an
   hour has passed since the last message, reading memory first summarises the
   old session. That is one or two extra model calls plus a sheet write, and
   they run before the answer model can even start. The owner uses the bot in
   bursts, so this hits most first messages.
2. **Memory and flow-state writes can fail silently.** Apps Script reports a
   failure as an HTTP 200 with `{"error": ...}`. The cellar writes check for
   this, but the memory save and the flow-state save do not, and the memory
   save hides any failure without logging it. One way this can happen: a
   Google Sheets cell holds at most 50,000 characters, and 30 stored messages
   with long Hebrew answers can come close to that. Past that point, every save
   fails until the session expires, and the bot has no memory of the current
   conversation.
3. **The chat reads the cellar from a second source.** The sommelier answer
   and the photo pairing read the cellar from the public CSV export
   (`WINE_CSV_URL`), not through `CellarBackend`:
   - the export can lag the live sheet, so right after "פתחתי את הפלם" the next
     question may still see the bottle as closed;
   - it costs one more network call per message;
   - it is a second read path, which constitution §3 rules out.

   The spec 009 bundle already returns every bottle (columns A-N plus status),
   which is everything the CSV formatter uses.

## User stories
- As the owner, the first question after a break is answered as fast as any
  other question.
- As the owner, the bot still remembers the earlier session when I come back
  after a break.
- As the owner, if the bot can't save our conversation or a flow step, it
  logs this instead of failing silently, and a flow step I'm in the middle of
  tells me instead of hanging.
- As the owner, right after I mark a bottle open (or add, edit or delete one),
  my next question sees the change.

## Acceptance criteria

### A. The session summary happens after the reply
1. **No summary before the answer.** When the stored session has expired, the
   answer model starts as soon as the reads are in. No model call or sheet
   write for the summary happens before the reply is sent.
2. **Context is not lost** (decision 1). The answer to the first message of a
   new session still has the earlier session. Recommended: the expired
   messages are passed to the model as earlier turns for this one answer,
   alongside the existing long-term summary.
3. **Summary after the reply.** After the reply is sent, the expired session
   is summarised into the long-term summary (and compressed if it is over the
   existing 600-word limit), and the new turn starts a fresh active history.
   Both are saved in ONE memory write, instead of today's two.
4. **Failure keeps today's behavior.** If the summary call fails, the existing
   long-term summary is kept as is, and the new turn is still saved on top of a
   cleared active history. The reply is never affected.
5. **Unread memory is still never overwritten** (spec 009 AC 9). If memory
   could not be read, nothing is summarised and the turn is saved only after a
   fresh read succeeds.
6. **Only a delivered answer triggers it.** When the orchestrator acts instead
   of answering (the draft is dropped), no summary runs and no memory is
   written. The next chat answer does it.

### B. Writes that fail are noticed
7. **Memory writes are checked.** A memory save or clear whose reply is not
   `{"status": "success"}` counts as failed. It is logged as one line with the
   action and the error text, never the message content. The request snapshot
   is updated only after a successful write.
8. **Flow-state writes are checked.** A flow-state save or clear whose reply is
   not a success counts as failed and raises, like a network error does today.
   A user in the middle of a flow gets the existing error reply ("⚠️ שגיאה
   בעיבוד הבקשה. נסה שוב.") instead of a flow that silently doesn't advance.
9. **The stored history stays under the cell limit** (decision 2). Before a
   memory save, the oldest exchanges (user + model pairs) are dropped until the
   stored history is at most 40,000 characters as JSON, as well as at most 30
   messages (today's cap). The newest exchange is always kept, cut if it is
   longer than the limit on its own.

### C. One cellar source
10. **The chat and photo paths read the cellar from `CellarBackend`.** The
    inventory text given to the model is built from `list_wines()`, which
    the request bundle answers. No request reads `WINE_CSV_URL`.
11. **Same content as today.** For each bottle that has a winery and a wine
    name and is not `Finished`, the text includes:
    - winery and wine name;
    - vintage and grapes;
    - status and purpose;
    - `המלצת פתיחה`.

    It is labelled so the existing prompt rules still apply (Open first,
    enforce `המלצת פתיחה`).
12. **An unreadable cellar is not an empty cellar** (decision 3). If the
    cellar list could not be read, the model is told the inventory is
    unavailable right now, not that the cellar is empty, so it doesn't say "you
    have no wine".
13. **A write in the same request is visible.** After a cellar write, the next
    inventory read in the same request reads fresh (the existing spec 009
    behavior), so a following question in a later request sees the change.
14. **Either deploy order works.** On the old Apps Script (no `bundle`),
    `list_wines()` makes its own read, as today. `WINE_CSV_URL` is no longer
    required; removing it from Vercel is a separate owner step.

### D. Proof
15. **Tested.** Unit tests with fakes cover:
    - an expired session answered with no summary call before the reply, and
      the one combined write after it;
    - summary failure;
    - unread memory;
    - a dropped draft (orchestrator acted);
    - an `{"error"}` reply on a memory write and on a flow-state write;
    - the 40,000-character cap, including one exchange over the limit;
    - the inventory built from `list_wines()`, including Finished and blank rows
      skipped and an unreadable list.
16. **Measured live.** One smoke run (spec 008) after deploy passes, with a
    median reply no slower than the last recorded run. The TIMING lines show
    no `csv` stage.

## Decisions for the owner
1. **Context on the first message after a break.** Recommended: pass the
   expired messages to the model as earlier turns for that one answer. Its
   context then matches today's (today the model sees the fresh summary, which
   is built from those same messages), with no wait. The alternative, the old
   summary only, is simpler but forgets the last session for that one answer.
2. **History cap: 40,000 characters.** That leaves room under the 50,000-
   character cell limit for JSON escaping and the timestamps. A lower cap
   forgets more of a long session; a higher one risks the limit.
3. **No CSV fallback.** Recommended: drop the CSV entirely. A fallback would
   only be used when Apps Script fails, it would keep the lag problem in
   exactly those moments, and it is the second read path that constitution §3
   forbids.

## Non-goals (explicitly out of scope)
- Replacing `gemini-3.1-flash-lite` before its 2027-05-07 shutdown (its own
  change, with a live check of the free-tier replacement).
- Thinking level, structured output and a request timeout for Gemini calls
  (review items 6-7; a later spec).
- `LockService` in `apps_script.js`, and finding the memory sheet by name
  instead of `getActiveSheet()` (review item 10).
- Any change to `apps_script.js`. This spec is Python only.
- Removing `WINE_CSV_URL` from the Vercel project settings.

## Constitution check
- **§2 stateless:** the summary moves later inside the same request; nothing
  is kept between requests.
- **§3 one data boundary:** C removes the second cellar read path; this spec
  brings the code back in line with §3.
- **§4 always 200:** the after-reply summary and write never raise out of the
  request.
- **§5 resilient AI:** a failed summary keeps the old summary (AC 4); the
  answer never waits on it.
- **§7 no em dashes:** the new inventory-unavailable line given to the model
  and any new user-facing text use a plain hyphen.
- **§10:** CLAUDE.md and README mention `WINE_CSV_URL` as required. They are
  updated in the same change as the code.
