"""Regression cases for rolling drafts, glossary ownership and observed writes."""
from dataclasses import replace
from pathlib import Path
from threading import Event
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from microsoft_pinyin.__main__ import Companion, inserted_at_caret, needs_insert_evidence
from microsoft_pinyin.desktop import Caret, SelectedText
from microsoft_pinyin.proofread import Correction
from microsoft_pinyin.selection_tools import SelectionTools
from microsoft_pinyin.terms import TermBook,extract
from microsoft_pinyin.term_window import preview,synchronize,undo


class FollowupChecks(unittest.TestCase):
    def test_drafts_and_real_append(self):
        old=Caret(8,(3,),(1,1,1,14),"甲"*255+"乙","","",True)
        other=replace(old,left="乙"+"丙"*255)
        self.assertFalse(inserted_at_caret(old,other))
        self.assertFalse(needs_insert_evidence(old,other))
        self.assertFalse(inserted_at_caret(old,old))
        for addition in ("。","新"*32,"文"*255):
            doc=old.left+addition
            new=replace(old,left=doc[-256:],head_distance=len(doc)-256)
            self.assertTrue(inserted_at_caret(old,new) if len(addition)<240 else needs_insert_evidence(old,new))
        huge=replace(old,left="戊"*256,head_distance=510)
        self.assertFalse(inserted_at_caret(old,huge))
        self.assertTrue(needs_insert_evidence(old,huge))

    def test_mixed_identifiers_and_english_substrings(self):
        book=TermBook(None)
        book.remember("art")
        edit=Correction("测试","port","纠错",prefix="part")
        self.assertFalse(book.protects("serial part",edit))
        for text,expected in (("the art",True),("part",False),("cart",False),("_art",False)):
            self.assertEqual(book.protects(text,replace(edit,prefix="art",insert="ort")),expected)
        self.assertFalse(book.protects("art",replace(edit,prefix="art",insert="ort"),"ist"))
        self.assertFalse(book.protects("art",replace(edit,prefix="art",insert="ort"),"ist",False))
        book.remember("银盘阵列")
        self.assertTrue(book.protects("银盘",replace(edit,prefix="银盘",insert="云盘"),"阵列"))
        for term in ("Mica分割器","YOLO缺陷头","P3检测头"):
            lines=["检查"+term+"的输出","对比"+term+"参数","请更新"+term]
            with patch("microsoft_pinyin.terms.structured",return_value={"terms":[term]}):
                self.assertEqual(extract(None,lines,[],Event()),{term:3})

    def test_native_sync_interrupted_after_add(self):
        for reply,state in (("确认原来已有","external"),("确认由助手添加","owned")):
            book=TermBook(None)
            book.remember("样本")
            key,action=preview(book,["样本"],set())[0]
            native=Mock()
            native.add.side_effect=TimeoutError("readback")
            with self.assertRaises(TimeoutError): synchronize(book,native,key,action)
            native.scan.return_value={key}
            self.assertEqual(preview(book,["样本"],native.scan()),[(key,"待核对来源")])
            synchronize(book,native,key,"系统已有")
            self.assertEqual(book.entries["样本"]["state"],"adding")
            synchronize(book,native,key,reply)
            self.assertEqual(book.entries["样本"]["state"],state)
            if state=="owned":
                undo(book,native,"样本")
                native.remove.assert_called_once_with(key)
            else:
                with self.assertRaises(ValueError): undo(book,native,"样本")
                native.remove.assert_not_called()

    def test_zero_hides_only_automatic_proof(self):
        app=Companion.__new__(Companion)
        app.disabled_here=set()
        app.settings=dict(keys=["Ctrl+1"],delay_ms=0,proofread=True,proof_delay_ms=0,
                          proof_auto_hide=True,proof_hide_seconds=0)
        app.schedule(15,2)
        self.assertFalse(app.check_at)
        self.assertFalse(app.handled)
        app.settings["proof_auto_hide"]=False
        app.schedule(16,1)
        self.assertEqual(app.check_at,16)

    def test_selection_write_once_then_confirm_rejection_or_partial(self):
        for changed,confirmed,expected in ((False,False,"原文未变"),(True,False,"未能确认"),(True,True,"已读回")):
            app=Mock(terms=TermBook(None))
            tools=SelectionTools(app)
            target=SelectedText(8,(3,),(0,1,1,10),"原文",Mock())
            target.span.CompareEndpoints.return_value=0
            tools.target=target
            tools.preview="新文字"
            app.desktop.snapshot.return_value=target
            app.native.find.return_value=False
            app.desktop.selection_context.return_value=(Mock(),"左","右")
            tools.click("采用")
            app.desktop.selection_matches.return_value=confirmed
            state=Caret(8,(3,),(0,0,1,10),"左新","右","",False) if changed else target
            with patch("microsoft_pinyin.selection_tools.time.monotonic",return_value=tools.verification[-1]+1):
                tools.verify(state)
            self.assertIn(expected,app.record.call_args.args[1])
            app.desktop.replace_selection.assert_called_once_with(target,"新文字")


if __name__ == "__main__":
    unittest.main()

