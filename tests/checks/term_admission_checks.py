"""Admission guards apply after any model proposal and only to automatic learning."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from microsoft_pinyin.terms import TermBook, extract, fragments, learn_batch


class AdmissionChecks(unittest.TestCase):
    def test_frequent_words_cannot_be_admitted_even_if_model_returns_them(self):
        lines=["请记录云母缺陷和问题","在报告中标出云母缺陷和问题","再次核对云母缺陷和问题"]
        with patch("microsoft_pinyin.terms.structured",return_value={"terms":["问题","母缺","云母缺陷","未出现的词"]}):
            self.assertEqual(extract(None,lines,[],Event()),{"云母缺陷":3})

    def test_distinct_fragments_private_samples_and_blocked_entries(self):
        with patch("microsoft_pinyin.terms.structured") as request:
            self.assertEqual(extract(None,["检查 FluxProbe"]*4,[],Event()),{})
            self.assertEqual(extract(None,["检查 FluxProbe","更新 FluxProbe","发往 x@example.org 的 FluxProbe"],[],Event()),{})
            self.assertEqual(learn_batch(None,["试用 FluxProbe","更新 FluxProbe","对比 FluxProbe"],
                                         {"fluxprobe":{"state":"blocked","count":1}},Event()),{})
            request.assert_not_called()

    def test_ordinary_words_are_filtered_before_request(self):
        with patch("microsoft_pinyin.terms.structured") as request:
            self.assertFalse(extract(None,["修复内容","内容有问题","请补充内容"],[],Event()))
            self.assertFalse(extract(None,["Update this file","Update the settings","Update our report"],[],Event()))
            request.assert_not_called()

    def test_boundaries_and_multiword_identifiers(self):
        self.assertNotIn("母缺",fragments("检测云母缺陷"))
        self.assertIn("FluxProbe engine",fragments("we use FluxProbe engine"))
        self.assertNotIn("model report",fragments("model, report"))
        self.assertNotIn("log",fragments("catalog entry"))

    def test_legacy_manual_and_automatic_origin(self):
        with TemporaryDirectory() as folder:
            path=Path(folder)/"terms.json"
            book=TermBook(path)
            book.remember("问题")
            self.assertEqual(book.entries["问题"]["origin"],"manual")
            book.remember("云母缺陷",3,origin="auto")
            self.assertEqual(TermBook(path).entries["云母缺陷"]["origin"],"auto")
            book.remember("云母缺陷")
            self.assertEqual(book.entries["云母缺陷"]["origin"],"manual")
            record=dict(book.entries["问题"])
            del record["origin"]
            book.put("问题",record)
            self.assertEqual(TermBook(path).entries["问题"],record)


if __name__ == "__main__":
    unittest.main()
