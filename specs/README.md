# specs/ — Spec-Driven Development

This project is built spec-first. Specifications are the source of truth; the
agent implements from them rather than from ad-hoc prompts.

## The loop (one pass per feature)

```
Constitution  →  Specify  →  Plan  →  Tasks  →  Implement
 (this folder)    spec.md     plan.md  tasks.md  (code + tests + smoke)
                     ▲ human approval at every arrow ▲
```

1. **Specify** (`spec.md`) — WHAT & WHY: user stories, acceptance criteria,
   explicit non-goals. No implementation detail.
2. **Plan** (`plan.md`) — HOW: architecture, files touched, data shapes, risks,
   how each acceptance criterion is met — all checked against the constitution.
3. **Tasks** (`tasks.md`) — ordered, independently testable steps with
   checkboxes.
4. **Implement** — code task-by-task, keep the suite green, then a live smoke
   test for any external contract, then a PR.

Each artifact is approved before the next is written (constitution §9).

## Layout

```
specs/
  constitution.md           stable principles the agent is bound by
  templates/                blank artifacts to copy per feature
  NNN-feature-slug/         one folder per feature
    spec.md  plan.md  tasks.md
```

## Status

| # | Feature | Spec | Plan | Tasks | Done |
|---|---------|------|------|-------|------|
| 001 | Voice input + Tier-1 UX | approved | approved | approved | ✅ live-verified |
| 002 | Photo → wine info | approved | approved | approved | ✅ live-verified |
| 003 | Open / Finish a bottle | approved | approved | approved | ✅ live-verified |
| 004 | Smart photo (wine vs food) | approved | approved | approved | ✅ live-verified |
| 005 | Remove a bottle (/delete) | approved | approved | approved | code done; redeploy + manual live check pending (the automated smoke never writes the cellar, so it cannot cover a delete) |
| 006 | Orchestrator (NL router) | approved | approved | approved | partly live-verified 2026-11-11: questions route to chat and answer (smoke 8/8); action phrases, "רק שאלה" and voice still need a manual check |
| 007 | Faster replies (cut serial round trips) | approved | approved | approved | ✅ live-measured 2026-10-01: median reply 17.2 s vs 54.3 s (AC 6 met); Apps Script read timeouts remain (AC 11 partial) |
| 008 | Automated live smoke test (/api/smoke + daily cron) | approved | approved | approved | ✅ live 2026-10-01 (first run 5/8, failures are Apps Script timeouts); amended: runs only after a change |
| 009 | One Apps Script read per message | approved | approved | approved | code merged (#24); legacy path live-verified 2026-11-11 (smoke 8/8, median 5.0 s, no failed read); `apps_script.js` redeploy + 3 runs for AC 7 pending (owner) |
| 010 | Author credit (/about, /help, bot profile) | approved | folded into spec | folded into spec | code done; `/start` after deploy pushes the profile (owner) |
| 011 | Faster first reply, no silent memory loss, one cellar source | approved | approved | approved | code done (T1-T8); deploy + smoke + owner's first-message-after-an-hour check pending |
