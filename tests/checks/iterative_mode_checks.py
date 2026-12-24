"""Regression checks for progressive positions, early stops, settings and caret-only requests."""
import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import Mock, patch

import recent_proof_checks
from microsoft_pinyin import __main__ as main
from microsoft_pinyin import preferences
from microsoft_pinyin.continuation import prediction_data, suggestions
from microsoft_pinyin.iterative_review import DEFAULT_PROMPT, IterativeReview
from microsoft_pinyin.recent_proof import RecentReview
from microsoft_pinyin.proof_options import revised
from microsoft_pinyin.settings_ui import SettingsWindow


class Modes(unittest.TestCase):
    def test_independent_positions(self):
        left="Earlier. The ofice will reopne in Febuary."
        review=RecentReview(Mock(),left,"",len(left),None,"平衡",lambda _:False)
        runner=IterativeReview(review,"Only spelling.")
        fixes=[("ofice","office"),("reopne","reopen"),("Febuary","February")]
        with patch("microsoft_pinyin.iterative_review.structured",
                   side_effect=[{"edits":[dict(zip(("from","to","occurrence"),(a,b,1)))]} for a,b in fixes]) as model:
            token=threading.Event()
            for i in range(3):
                rows=runner.advance(token)
                self.assertEqual([revised(left,r) for r in rows],
                                 [left.replace(a,b) for a,b in fixes[:i+1]])
                self.assertEqual(runner.expand,i<2)
            self.assertEqual(runner.advance(token),rows)
            self.assertEqual(model.call_count,3)
            self.assertTrue(model.call_args.args[1].startswith("Only spelling."))
            self.assertIs(model.call_args.args[4],token)

    def test_stop_on_empty_protected_or_locked(self):
        left="请核队编号。"
        for block, answers, n in [(False,[[]],0),(True,[[("核队","核对")]],0),
                                  (False,[[("核队","核对")],[("核对","核队")]],1)]:
            run=IterativeReview(RecentReview(Mock(),left,"",len(left),None,"平衡",lambda _:block),"")
            with patch("microsoft_pinyin.iterative_review.structured",
                       side_effect=[{"edits":[{"from":a,"to":b,"occurrence":1} for a,b in items]} for items in answers]):
                for _ in answers: rows=run.advance(None)
            self.assertFalse(run.expand)
            self.assertEqual(len(rows),n)

    def test_adjacent_edits_with_shared_display_context(self):
        for fixes in ((("报到","报道"),("以经","已经")),(("以经","已经"),("报到","报道"))):
            left="这篇报到以经发布。"
            runner=IterativeReview(RecentReview(Mock(),left,"",len(left),None,"平衡",lambda _:False),"")
            for old,new in fixes: runner.add({"from":old,"to":new,"occurrence":1})
            self.assertEqual([revised(left,row) for row in runner.rows],[left.replace(a,b) for a,b in fixes])
            self.assertEqual(runner.text,"这篇报道已经发布。")

    def test_infill_inserts_only_missing_text_at_literal_boundary(self):
        for word,right,wanted in (("学习","习模型","学"),("学习","框架","学习"),("学习","学习模型",None),
                                  ("看看","效果","看看"),("看看","看效果","看"),("学习"," 习模型","学习")):
            token=dict(bytes=list(word.encode()),logprob=0,id=1)
            model=Mock()
            model.request.return_value={"completion_probabilities":[dict(token,top_logprobs=[token])]}
            rows=suggestions(model,"我们试着",right,set(),infill=True)
            self.assertEqual([r.insert for r in rows],[wanted] if wanted else [])
        from microsoft_pinyin.terms import TermBook
        book=TermBook(None)
        book.remember("机器学习模型")
        term=book.completion("我们使用机器","模型。")
        self.assertEqual((term.label,term.prefix,term.insert),("机器学习模型","机器","机器学习"))

    def test_caret_only_scheduler(self):
        for enabled in (True,False):
            app=recent_proof_checks.RecentChecks().app()
            app.future=None
            old=app.last
            new=replace(old,left=old.left[:-2],right=old.left[-2:])
            app.desktop.snapshot.return_value=new
            app.settings.update(caret_prediction=enabled, delay_ms=160,keys=["F8"])
            app.tick()
            self.assertEqual(app.handled,not enabled)
            self.assertEqual(app.check_at,0)
            self.assertEqual(app.caret_only,enabled)
            self.assertFalse(main.moved_inside_text(old,replace(new,control=(2,))))
            self.assertFalse(main.moved_inside_text(old,replace(new,left="替换"+new.left[2:])))

    def test_decode_routes(self):
        backend=Mock()
        data={"completion_probabilities":[{"bytes":list(b"Py")},{"bytes":list(b"T")}]}
        backend.complete.side_effect=[data,{"extended":True}]
        self.assertEqual(prediction_data(backend,"abc","",None,True,True),{"extended":True})
        self.assertEqual([c.args[1] for c in backend.complete.call_args_list],[2,5])
        backend.request.return_value=data
        self.assertIs(prediction_data(backend,"左","右",None,True,True),data)
        self.assertEqual(backend.request.call_args.args[1]["input_suffix"],"右")

    def test_settings_roundtrip(self):
        import tkinter as tk
        from tkinter import ttk
        with TemporaryDirectory() as tmp, patch.object(preferences,"PREFS",Path(tmp)/"old.json"):
            model=Path(tmp)/"test.gguf"
            model.write_bytes(b"GGUF")
            preferences.PREFS.write_text(json.dumps(dict(model=str(model),proof_strategy="充分复核")),"utf8")
            cfg=preferences.load()
            self.assertTrue(all(cfg[n] for n in ("iterative_proof","fast_prediction","infill_prediction","caret_prediction")))
            ui=SettingsWindow(cfg,preferences.save)
            try:
                def tree(w):
                    for child in w.winfo_children():
                        yield child
                        yield from tree(child)
                widgets=list(tree(ui.root))
                prompt=next(w for w in widgets if isinstance(w,tk.Text))
                prompt.delete("1.0","end")
                prompt.insert("1.0","只检查错别字")
                ui.auto_mode.set("充分复核")
                ui.request_key.set("Ctrl+Shift+J")
                self.assertFalse(ui.flags["spelling_filter"].get())
                ui.flags["spelling_filter"].set(True)
                for name in ("fast_prediction","infill_prediction","caret_prediction"):
                    ui.flags[name].set(False)
                ui.button.invoke()
                saved=preferences.load()
                self.assertFalse(any(saved[n] for n in ("iterative_proof","fast_prediction","infill_prediction","caret_prediction")))
                self.assertEqual(saved["iterative_prompt"],"只检查错别字")
                self.assertEqual(saved["proof_strategy"],"充分复核")
                self.assertEqual(saved["request_key"],"Ctrl+Shift+J")
                self.assertTrue(saved["spelling_filter"])
                ui.finished("已应用",applied=True)
                ui.request_key.set("")
                ui.button.invoke()
                self.assertEqual(preferences.load()["request_key"],"")
                next(w for w in widgets if isinstance(w,ttk.Button) and w.cget("text")=="恢复默认提示词").invoke()
                self.assertEqual(prompt.get("1.0","end-1c"),DEFAULT_PROMPT)
            finally:
                ui.root.destroy()


if __name__=="__main__":
    unittest.main(defaultTest="Modes")
