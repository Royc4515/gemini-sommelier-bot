"""
tests/test_chat_memory.py
"""

import json
import os
import unittest
from unittest.mock import MagicMock, patch

os.environ["SHEETS_MEMORY_URL"] = "http://fake-webhook.com"

from chat_memory import ChatMemory


class TestChatMemory(unittest.TestCase):
    def setUp(self):
        self.memory = ChatMemory()

    @patch("urllib.request.urlopen")
    def test_get_context_empty(self, mock_urlopen):
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps({}).encode("utf-8")
        mock_urlopen.return_value.__enter__.return_value = mock_resp

        context = self.memory.get_context("123")
        self.assertEqual(context.history, [])
        self.assertEqual(context.summary, "")
        self.assertFalse(context.expired)

    @patch("urllib.request.urlopen")
    def test_get_context_tolerates_non_numeric_updated_at(self, mock_urlopen):
        # A blank / text timestamp cell must not crash every chat answer.
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps({
            "active_history": [], "long_term_summary": "prefers Syrah",
            "updated_at": "",
        }).encode("utf-8")
        mock_urlopen.return_value.__enter__.return_value = mock_resp

        context = self.memory.get_context("123")
        self.assertEqual(context.history, [])
        self.assertEqual(context.summary, "prefers Syrah")

    @patch("urllib.request.urlopen")
    def test_get_context_non_dict_document(self, mock_urlopen):
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps(["unexpected"]).encode("utf-8")
        mock_urlopen.return_value.__enter__.return_value = mock_resp
        # Unreadable, not empty: the caller must not save over it (spec 009 AC 9).
        self.assertIsNone(self.memory.get_context("123"))

    @patch("urllib.request.urlopen")
    def test_save_turn(self, mock_urlopen):
        mock_resp_get = MagicMock()
        mock_resp_get.read.return_value = json.dumps({
            "active_history": [],
            "long_term_summary": "",
            "updated_at": 0
        }).encode("utf-8")
        
        mock_resp_post = MagicMock()
        mock_resp_post.read.return_value = b'{"status": "success"}'

        # Needs two responses for save_turn (fetch, then write)
        mock_urlopen.return_value.__enter__.side_effect = [mock_resp_get, mock_resp_post]

        self.memory.save_turn("123", "User message", "Bot message")
        
        # Verify the post was made with the updated history
        self.assertEqual(mock_urlopen.call_count, 2)
        post_req = mock_urlopen.call_args_list[1][0][0]
        self.assertEqual(post_req.method, "POST")
        
        payload = json.loads(post_req.data.decode("utf-8"))
        self.assertEqual(len(payload["active_history"]), 2)
        self.assertEqual(payload["active_history"][0]["role"], "user")
        self.assertEqual(payload["active_history"][1]["role"], "model")

    @patch("urllib.request.urlopen")
    def test_clear(self, mock_urlopen):
        mock_resp_post = MagicMock()
        mock_resp_post.read.return_value = b'{"status": "success"}'
        mock_urlopen.return_value.__enter__.return_value = mock_resp_post

        self.memory.clear("123")
        
        self.assertEqual(mock_urlopen.call_count, 1)
        post_req = mock_urlopen.call_args_list[0][0][0]
        self.assertEqual(post_req.method, "POST")
        payload = json.loads(post_req.data.decode("utf-8"))
        self.assertEqual(payload["active_history"], [])

if __name__ == "__main__":
    unittest.main()


# ======================================================================
# Spec 011: the session summary after the reply, checked writes, size cap
# ======================================================================

import contextlib  # noqa: E402
import io  # noqa: E402
import time  # noqa: E402
from concurrent.futures import ThreadPoolExecutor  # noqa: E402

os.environ.setdefault("GEMINI_API_KEY", "fake")
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "123:FAKE")

# Stub the google-genai SDK before chat_flow (via sommelier_ai) is imported,
# as the other suites do, so this file runs without the SDK installed.
import sys  # noqa: E402
import types  # noqa: E402
_google_pkg = sys.modules.get("google") or types.ModuleType("google")
_genai_mod = types.ModuleType("google.genai")
_types_mod = types.ModuleType("google.genai.types")
_types_mod.GenerateContentConfig = MagicMock()
_types_mod.HttpOptions = MagicMock()
_genai_mod.types = _types_mod
_genai_mod.Client = MagicMock()
_google_pkg.genai = _genai_mod
sys.modules.setdefault("google", _google_pkg)
sys.modules.setdefault("google.genai", _genai_mod)
sys.modules.setdefault("google.genai.types", _types_mod)

import chat_flow  # noqa: E402
import chat_memory  # noqa: E402
import request_reads  # noqa: E402
from chat_memory import MemoryContext  # noqa: E402

_OLD = [{"role": "user", "text": "מה עם הפלם?", "ts": 1},
        {"role": "model", "text": "תפתח אותו בשבת", "ts": 1}]


class FakeMemoryApi:
    """Stands in for AppsScriptClient on the memory protocol; logs every call."""

    configured = True

    def __init__(self, doc=None, write_reply=None, log=None):
        self.doc = doc if doc is not None else {
            "active_history": list(_OLD), "long_term_summary": "אוהב סירה",
            "updated_at": time.time()}
        self.write_reply = write_reply or {"status": "success"}
        self.log = log if log is not None else []
        self.posts = []

    def redact(self, text):
        return text

    def get_json(self, params):
        self.log.append("read")
        return dict(self.doc)

    def post_json(self, payload):
        self.log.append("write")
        self.posts.append(payload)
        return self.write_reply


def _expired_doc():
    return {"active_history": list(_OLD), "long_term_summary": "אוהב סירה",
            "updated_at": time.time() - ChatMemory.SESSION_TIMEOUT_SEC - 60}


class SessionFoldTests(unittest.TestCase):
    def setUp(self):
        self.log = []
        self.summarize = patch("sommelier_ai.SommelierAI.summarize",
                               side_effect=self._summarize)
        self.summarize.start()
        self.addCleanup(self.summarize.stop)
        self.summary_reply = "• פלם בשבת"

    def _summarize(self, prompt, text):
        self.log.append("summarize")
        if isinstance(self.summary_reply, Exception):
            raise self.summary_reply
        return self.summary_reply

    def memory_with(self, api):
        memory = ChatMemory()
        memory._api = api
        return memory

    def test_reading_an_expired_session_neither_summarises_nor_writes(self):
        api = FakeMemoryApi(_expired_doc(), log=self.log)
        context = self.memory_with(api).get_context("1")
        self.assertEqual(context, MemoryContext(_OLD, "אוהב סירה", expired=True))
        self.assertEqual(self.log, ["read"])                  # AC 1

    def test_a_live_session_is_not_expired(self):
        context = self.memory_with(FakeMemoryApi(log=self.log)).get_context("1")
        self.assertFalse(context.expired)

    def test_an_expired_session_is_folded_and_saved_in_one_write(self):
        api = FakeMemoryApi(_expired_doc(), log=self.log)
        memory = self.memory_with(api)
        memory.save_turn("1", "q", "a", context=memory.get_context("1"))
        self.assertEqual(self.log, ["read", "summarize", "write"])    # AC 3
        written = api.posts[0]
        self.assertEqual([m["text"] for m in written["active_history"]], ["q", "a"])
        self.assertEqual(written["long_term_summary"], "אוהב סירה\n• פלם בשבת")

    def test_a_failed_summary_keeps_the_old_summary_and_still_saves(self):
        self.summary_reply = RuntimeError("All fallback models exhausted")
        api = FakeMemoryApi(_expired_doc(), log=self.log)
        memory = self.memory_with(api)
        with contextlib.redirect_stderr(io.StringIO()):
            memory.save_turn("1", "q", "a", context=memory.get_context("1"))
        written = api.posts[0]                                          # AC 4
        self.assertEqual(written["long_term_summary"], "אוהב סירה")
        self.assertEqual([m["text"] for m in written["active_history"]], ["q", "a"])

    def test_a_long_summary_is_compressed(self):
        self.summary_reply = "מילה " * (ChatMemory.MAX_SUMMARY_WORDS + 10)
        api = FakeMemoryApi(_expired_doc(), log=self.log)
        memory = self.memory_with(api)
        memory.save_turn("1", "q", "a", context=memory.get_context("1"))
        self.assertEqual(self.log.count("summarize"), 2)

    def test_no_context_rereads_and_folds_an_expired_session(self):
        api = FakeMemoryApi(_expired_doc(), log=self.log)
        self.memory_with(api).save_turn("1", "q", "a", context=None)   # AC 5
        self.assertEqual(self.log, ["read", "summarize", "write"])

    def test_a_live_session_appends_without_summarising(self):
        api = FakeMemoryApi(log=self.log)
        memory = self.memory_with(api)
        memory.save_turn("1", "q", "a", context=memory.get_context("1"))
        self.assertNotIn("summarize", self.log)
        texts = [m["text"] for m in api.posts[0]["active_history"]]
        self.assertEqual(texts, ["מה עם הפלם?", "תפתח אותו בשבת", "q", "a"])

    def test_an_unconfirmed_write_is_logged_once_and_not_cached(self):
        api = FakeMemoryApi(write_reply={"error": "Exception: more than the maximum "
                                                  "of 50000 characters"}, log=self.log)
        memory = self.memory_with(api)
        with request_reads.scope():
            with contextlib.redirect_stderr(io.StringIO()) as err:
                memory.save_turn("1", "q", "a", context=MemoryContext())   # no raise
                memory.clear("1")
            status, _ = request_reads.lookup_memory("1")
        lines = [ln for ln in err.getvalue().splitlines() if ln]
        self.assertEqual(len(lines), 2)                                   # AC 7
        self.assertIn("memory save failed", lines[0])
        self.assertIn("50000 characters", lines[0])
        self.assertNotIn("q", lines[0].split("failed:")[0])
        self.assertIn("memory clear failed", lines[1])
        self.assertEqual(status, request_reads.MISS)   # nothing cached as written


class CapHistoryTests(unittest.TestCase):
    def _pairs(self, n, text="x"):
        out = []
        for i in range(n):
            out += [{"role": "user", "text": f"{text}{i}", "ts": i},
                    {"role": "model", "text": f"{text}{i}", "ts": i}]
        return out

    def test_small_history_is_unchanged(self):
        history = self._pairs(3)
        self.assertEqual(ChatMemory._cap_history(history), history)

    def test_count_cap_keeps_the_newest_30(self):
        capped = ChatMemory._cap_history(self._pairs(20))
        self.assertEqual(len(capped), ChatMemory.MAX_ACTIVE_MESSAGES)
        self.assertEqual(capped[-1]["text"], "x19")

    def test_size_cap_drops_oldest_exchanges_measured_unescaped(self):
        hebrew = "ת" * 3000           # 6 exchanges of ~6,000 chars = ~36,000+
        capped = ChatMemory._cap_history(self._pairs(10, hebrew))
        size = chat_memory._stored_size(capped)
        self.assertLessEqual(size, ChatMemory.MAX_HISTORY_CHARS)
        self.assertEqual(capped[-1]["text"], hebrew + "9")        # newest kept
        self.assertEqual(len(capped) % 2, 0)                      # whole exchanges
        # Escaped JSON (\\u05ea) would be ~6x larger and drop far more.
        self.assertGreater(len(capped), 6)

    def test_one_exchange_over_the_limit_is_cut_model_text_first(self):
        history = [{"role": "user", "text": "שאלה", "ts": 1},
                   {"role": "model", "text": "א" * 60000, "ts": 1}]
        capped = ChatMemory._cap_history(history)
        self.assertLessEqual(chat_memory._stored_size(capped), ChatMemory.MAX_HISTORY_CHARS)
        self.assertEqual(capped[0]["text"], "שאלה")
        self.assertTrue(capped[1]["text"].startswith("א"))
        self.assertEqual(history[1]["text"], "א" * 60000)          # input not mutated

    def test_saved_history_respects_the_cap(self):
        api = FakeMemoryApi(doc={"active_history": self._pairs(14, "ש" * 2000),
                                 "long_term_summary": "", "updated_at": time.time()})
        memory = ChatMemory()
        memory._api = api
        memory.save_turn("1", "q", "a", context=memory.get_context("1"))
        written = api.posts[0]["active_history"]
        self.assertLessEqual(chat_memory._stored_size(written), ChatMemory.MAX_HISTORY_CHARS)
        self.assertEqual([m["text"] for m in written[-2:]], ["q", "a"])


class ChatDraftOrderTests(unittest.TestCase):
    """Spec 011 AC 1, 2, 6 through the real ChatDraft."""

    def setUp(self):
        self.log = []
        self.api = FakeMemoryApi(_expired_doc(), log=self.log)
        patches = [
            patch.object(chat_memory, "AppsScriptClient", lambda timeout=8: self.api),
            patch("chat_flow._read_inventory", return_value="inv"),
            patch("sommelier_ai.SommelierAI.ask", side_effect=self._ask),
            patch("sommelier_ai.SommelierAI.summarize", side_effect=self._summarize),
            patch("telegram_client.TelegramClient.send_message", side_effect=self._send),
            patch("telegram_client.TelegramClient.send_chat_action"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.ask_kwargs = {}

    def _ask(self, **kwargs):
        self.log.append("ask")
        self.ask_kwargs = kwargs
        return "answer"

    def _summarize(self, prompt, text):
        self.log.append("summarize")
        return "• סיכום"

    def _send(self, *args, **kwargs):
        self.log.append("send")

    def test_expired_session_answers_first_then_folds_with_one_write(self):
        chat_flow.answer_chat("1", "q")
        self.assertEqual(self.log, ["read", "ask", "send", "summarize", "write"])
        # Decision 1: the expired messages reached the model as turns.
        self.assertEqual(self.ask_kwargs["history"], _OLD)
        self.assertEqual(self.ask_kwargs["long_term_summary"], "אוהב סירה")

    def test_a_dropped_draft_neither_summarises_nor_writes(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            draft = chat_flow.ChatDraft(pool, "1")
            draft.start("q")
            draft._answer.result()        # the model answered; the orchestrator acted
        self.assertNotIn("summarize", self.log)                    # AC 6
        self.assertNotIn("write", self.log)
