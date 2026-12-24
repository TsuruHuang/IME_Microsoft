"""Exercise the local grammar fast path without starting a model or touching the user's settings."""
import json
from pathlib import Path
import sys
import threading
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from microsoft_pinyin.proofread import generate


class Service:
    def __init__(self, result, original="保留", cancelled=None):
        self.result = result
        self.original = original
        self.calls = []
        self.cancelled = cancelled

    def request(self, path, data, timeout, cancelled):
        self.calls.append(path)
        if cancelled is not self.cancelled:
            raise AssertionError("different cancellation token")
        if cancelled is not None and cancelled.is_set():
            raise InterruptedError()
        if path == "/apply-template":
            return {"prompt": "synthetic prompt"}
        if path == "/completion":
            if isinstance(self.result, Exception):
                raise self.result
            return self.result
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({"text": self.original})}}]}


def choose(service, options, token=None, early=True):
    return generate(service, "合成测试", "样例", 32, token, choices=options, early_choice=early)


class ChoiceChecks(unittest.TestCase):
    def test_shorter_word_and_empty_choice(self):
        for answer, marker in [("试", '"试"'), ("试验", '"试验'), ("", '""')]:
            with self.subTest(answer=answer):
                s = Service({"stop_type": "word", "content": '{\n"text": ', "stopping_word": marker})
                self.assertEqual(choose(s, ["试", "试验", ""]), answer)
                self.assertEqual(s.calls, ["/apply-template", "/completion"])

    def test_ambiguous_or_incomplete_response_uses_original_chat(self):
        for reply in [
            {"stop_type": "word", "content": '{"text": "在正文里', "stopping_word": '"修改'},
            {"stop_type": "word", "content": '{"text": ', "stopping_word": '"未知'},
            {"stop_type": "limit", "content": '{"text":'},
            {"stop_type": "eos", "content": '{"text":"另一项"}'},
            RuntimeError("unsupported"),
        ]:
            s = Service(reply)
            self.assertEqual(choose(s, ["修改", "保留"]), "保留")
            self.assertEqual(s.calls[-1], "/v1/chat/completions")

    def test_literal_escape_or_key_collision_uses_chat(self):
        for options in [['"', "汉"], ["text", "物"]]:
            s = Service(None, options[1])
            self.assertEqual(choose(s, options), options[1])
            self.assertEqual(s.calls, ["/v1/chat/completions"])

    def test_disabled_path_and_cancellation(self):
        s = Service(None)
        self.assertEqual(choose(s, ["保留", "修改"], early=False), "保留")
        self.assertEqual(s.calls, ["/v1/chat/completions"])
        event = threading.Event()
        event.set()
        s = Service(None, cancelled=event)
        with self.assertRaises(InterruptedError):
            choose(s, ["保留", "修改"], event)
        self.assertEqual(s.calls, ["/apply-template"])


if __name__ == "__main__":
    unittest.main()

