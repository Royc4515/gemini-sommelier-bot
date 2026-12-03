"""
chat_memory.py — Memory Layer

Two-layer persistent conversation memory backed by a Google Sheets Webhook.
Zero heavy dependencies: uses stdlib urllib.request.

Layer 1 — active_history: Full message log for the current session.
Layer 2 — long_term_summary: AI-compressed summary that survives across sessions.
"""

import json
import sys
import time
from dataclasses import dataclass, field

from apps_script_client import AppsScriptClient, check_reply
import request_reads


class MemoryUnavailable(Exception):
    """This request already knows the memory can't be read (the bundle failed)."""


@dataclass(frozen=True)
class MemoryContext:
    """What one request read from memory (spec 011).

    *history* is what the model gets as earlier turns. When the stored session
    has *expired* (an hour idle) it is still the old session's messages: the
    first answer after a break keeps that context, and save_turn folds them
    into the summary only after the reply is out (spec 011 AC 1-3).
    """

    history: list = field(default_factory=list)
    summary: str = ""
    expired: bool = False


class ChatMemory:
    """Two-layer conversation memory backed by Google Sheets Webhook."""

    SESSION_TIMEOUT_SEC = 3600      # 1 hour
    MAX_ACTIVE_MESSAGES = 30        # Layer 1 cap (15 exchanges)
    # don't touch / a Sheets cell holds 50,000 characters; past it every save
    # fails until the session expires. 40,000 leaves room for timestamps and
    # escaping (spec 011 AC 9).
    MAX_HISTORY_CHARS = 40000
    MAX_SUMMARY_WORDS = 600         # Layer 2 re-compress threshold

    # Summarization prompts (injected into the model via SommelierAI.summarize)
    _SUMMARIZE_PROMPT = (
        "סכם את השיחה הבאה ב-3 עד 5 נקודות תמציתיות בעברית.\n"
        "התמקד ב: נושאים שנדונו, יינות שהוזכרו, העדפות שהתגלו, החלטות שנתקבלו.\n"
        "פורמט: כל נקודה בשורה חדשה המתחילה ב-•\n"
        "שיחה לסיכום:\n"
    )
    _COMPRESS_PROMPT = (
        "הטקסט הבא הוא סיכום מצטבר של שיחות עבר. הוא ארוך מדי.\n"
        "מזג אותו ל-5 עד 7 נקודות תמציתיות, מחק מידע מיושן או כפול, "
        "שמור רק את הנקודות החשובות ביותר.\n"
        "פורמט: כל נקודה בשורה חדשה המתחילה ב-•\n"
        "טקסט לצמצום:\n"
    )

    def __init__(self):
        # Same Apps Script deployment + secret the cellar talks to (one auth
        # path). don't touch / the old 5 s timeout failed EVERY read live (spec
        # 007: reads took ~7 s), silently answering with no history while the
        # write still succeeded.
        self._api = AppsScriptClient(timeout=15)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def get_context(self, chat_id: str) -> MemoryContext | None:
        """Read *chat_id*'s memory. No model call and no write (spec 011 AC 1).

        None means the history couldn't be read: answer without it, and don't
        save the turn on top of it (spec 009 AC 9; save_turn(context=None)
        re-reads first).
        """
        if not self._api.configured:
            return MemoryContext()
        try:
            doc = self._fetch_document(chat_id)
        except Exception:
            return None
        if not isinstance(doc, dict):
            return None
        return self._context_from_doc(doc)

    def save_turn(
        self,
        chat_id: str,
        user_msg: str,
        bot_msg: str,
        context: MemoryContext | None = None,
    ) -> None:
        """Persist a user+model turn, in ONE write. Never raises.

        Called after the reply was sent. *context* is what get_context read
        earlier in this request; if the session had expired, its messages are
        folded into the summary now and the turn starts a fresh history (spec
        011 AC 3). With no context the document is read first, and if it can't
        be read the turn is dropped: writing over an unread history would erase
        the whole conversation (spec 009 AC 9).
        """
        if not self._api.configured:
            return

        if context is None:
            try:
                # fresh: the user already has the reply, so one direct call is
                # fine even when the bundle said memory was unavailable.
                doc = self._fetch_document(chat_id, fresh=True)
                if not isinstance(doc, dict):
                    raise ValueError("memory document is not a mapping")
            except Exception as exc:
                sys.stderr.write(f"ERROR: memory unreadable, turn not saved: "
                                 f"{type(exc).__name__}: {self._api.redact(str(exc))}\n")
                return
            context = self._context_from_doc(doc)

        summary = context.summary
        history = list(context.history)
        if context.expired:
            summary = self._fold_session(history, summary)
            history = []

        now = time.time()
        history.append({"role": "user",  "text": user_msg, "ts": now})
        history.append({"role": "model", "text": bot_msg,  "ts": now})
        history = self._cap_history(history)

        try:
            self._write_document(chat_id, {
                "active_history": history,
                "long_term_summary": summary,
                "updated_at": now,
            })
        except Exception as exc:
            self._log_write_failure("save", exc)

    def clear(self, chat_id: str) -> None:
        """Erase both memory layers for *chat_id*. Never raises."""
        if not self._api.configured:
            return

        try:
            self._write_document(chat_id, {
                "active_history": [],
                "long_term_summary": "",
                "updated_at": time.time(),
            })
        except Exception as exc:
            self._log_write_failure("clear", exc)

    # ------------------------------------------------------------------
    # Private: session expiry and size
    # ------------------------------------------------------------------

    def _context_from_doc(self, doc: dict) -> MemoryContext:
        """A stored memory document as a MemoryContext; tolerant of sheet quirks."""
        active_history = doc.get("active_history") or []
        if not isinstance(active_history, list):
            active_history = []
        long_term_summary = doc.get("long_term_summary") or ""
        if not isinstance(long_term_summary, str):
            long_term_summary = str(long_term_summary)
        # The sheet cell can come back as "" or a formatted string; a non-number
        # must not crash every chat answer (treat it as an expired session).
        try:
            updated_at = float(doc.get("updated_at") or 0.0)
        except (TypeError, ValueError):
            updated_at = 0.0
        expired = (bool(active_history)
                   and (time.time() - updated_at) > self.SESSION_TIMEOUT_SEC)
        return MemoryContext(active_history, long_term_summary, expired)

    def _fold_session(self, expired_history: list[dict], existing_summary: str) -> str:
        """The summary with *expired_history* folded in. No write; never raises.

        A failed summary call keeps *existing_summary* as it is (spec 011 AC 4).
        """
        from sommelier_ai import SommelierAI   # noqa: PLC0415

        try:
            ai = SommelierAI()
            new_summary = ai.summarize(self._SUMMARIZE_PROMPT,
                                       _history_to_text(expired_history))
        except Exception as exc:
            sys.stderr.write(f"ERROR: session summary failed: {type(exc).__name__}\n")
            return existing_summary

        combined = f"{existing_summary}\n{new_summary}" if existing_summary else new_summary
        if len(combined.split()) > self.MAX_SUMMARY_WORDS:
            try:
                combined = ai.summarize(self._COMPRESS_PROMPT, combined)
            except Exception:
                pass
        return combined

    @classmethod
    def _cap_history(cls, history: list[dict]) -> list[dict]:
        """*history* trimmed to what one sheet cell can hold (spec 011 AC 9).

        Drops the oldest exchanges past MAX_ACTIVE_MESSAGES or past
        MAX_HISTORY_CHARS as stored; the newest exchange always stays, cut from
        the end of its texts (model reply first) if it is too long on its own.
        """
        history = list(history)
        while len(history) > cls.MAX_ACTIVE_MESSAGES and len(history) > 2:
            history = history[2:]
        while len(history) > 2 and _stored_size(history) > cls.MAX_HISTORY_CHARS:
            history = history[2:]
        excess = _stored_size(history) - cls.MAX_HISTORY_CHARS
        if excess > 0:
            history = [dict(msg) for msg in history]
            for msg in reversed(history):
                text = str(msg.get("text") or "")
                # Each removed character shrinks the stored JSON by at least one.
                msg["text"] = text[:max(0, len(text) - excess)]
                excess = _stored_size(history) - cls.MAX_HISTORY_CHARS
                if excess <= 0:
                    break
        return history

    def _log_write_failure(self, what: str, exc: Exception) -> None:
        # One line, never the conversation (spec 011 AC 7).
        sys.stderr.write(f"ERROR: memory {what} failed: {type(exc).__name__}: "
                         f"{self._api.redact(str(exc))[:300]}\n")

    # ------------------------------------------------------------------
    # Private: Webhook Communication
    # ------------------------------------------------------------------

    def _fetch_document(self, chat_id: str, fresh: bool = False) -> dict:
        """GET history from the Apps Script webhook, or this request's bundle.

        Raises MemoryUnavailable when the bundle (spec 009) already failed to
        read it, so the reply path degrades instead of calling again; *fresh*
        skips that and reads directly.
        """
        status, doc = request_reads.lookup_memory(str(chat_id))
        if status == request_reads.HIT:
            return doc
        if status == request_reads.FAILED and not fresh:
            raise MemoryUnavailable(chat_id)
        doc = self._api.get_json({"chat_id": chat_id})
        if isinstance(doc, dict):
            request_reads.store_memory(str(chat_id), doc)
        return doc

    def _write_document(self, chat_id: str, data: dict) -> None:
        """POST updated history to the Apps Script webhook (secret added by the client)."""
        document = {
            "active_history": data.get("active_history", []),
            "long_term_summary": data.get("long_term_summary", ""),
            "updated_at": data.get("updated_at", time.time()),
        }
        check_reply(self._api.post_json({"chat_id": chat_id, **document}),
                    ("success",), "memory write")
        # A later read in this request sees what was just written (and only
        # after it was confirmed).
        request_reads.store_memory(str(chat_id), document)


def _history_to_text(history: list[dict]) -> str:
    """Convert a raw history list to a human-readable conversation transcript."""
    lines = []
    for msg in history:
        if not isinstance(msg, dict):
            continue  # one malformed sheet entry must not lose the whole summary
        role_label = "אתה" if msg.get("role") == "user" else "הסומלייה"
        lines.append(f"{role_label}: {msg.get('text', '')}")
    return "\n".join(lines)


def _stored_size(history: list[dict]) -> int:
    """Characters *history* takes in the sheet cell: Apps Script stores it with
    JSON.stringify, which keeps Hebrew unescaped and adds no spaces."""
    return len(json.dumps(history, ensure_ascii=False, separators=(",", ":")))
