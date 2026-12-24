from concurrent.futures import Future
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from microsoft_pinyin.desktop import SelectedText
from microsoft_pinyin.preferences import parse_key
from microsoft_pinyin.iterative_review import ITERATIVE
from microsoft_pinyin.selection_tools import SelectionTools
from microsoft_pinyin.terms import TermBook


class Queue:
    def __init__(self): self.tasks=[]
    def submit(self,fn,*args,**kw):
        future=Future()
        self.tasks.append((future,fn,args,kw))
        return future
    def finish(self):
        future,fn,args,kw=self.tasks.pop(0)
        try: future.set_result(fn(*args,**kw))
        except Exception as exc: future.set_exception(exc)


class SelectionChecks(unittest.TestCase):
    def test_keyboard_and_mouse_chords(self):
        for spec,chord in {"+":(4,187),"Ctrl++":(6,187),"Ctrl+Shift+=":(6,187),
                           "Alt+-":(1,189),".":(0,190),"Ctrl+>":(6,190),"Num+":(0,107),
                           "Ctrl+Num-":(2,109),"Num.":(0,110),"Ctrl+/":(2,191),
                           "Ctrl+Mouse4":(2,5),"侧键2":(0,6),"中键":(0,4)}.items():
            self.assertEqual(parse_key(spec),chord,spec)
        for bad in ("","Ctrl+","Ctrl+Ctrl+.","Mouse1","Alt+Mouse6","++","1"):
            with self.assertRaises(ValueError): parse_key(bad)

    def test_progressive_whole_selection_and_cancellation(self):
        selected="The ofice. "+"正文。"*180+" End in Febuary."
        ui,state,app=self.setup_ui(selected)
        proposals=[dict(edits=[{"from":a,"to":b,"occurrence":1}]) for a,b in
                   (("ofice","office"),("Febuary","February"))]
        with patch("microsoft_pinyin.iterative_review.structured",side_effect=proposals+[ValueError("坏响应")]) as model:
            ui.click("检查错字")
            self.assertEqual(ui.phase,"working")
            app.pool.finish(); ui.observe(state)
            self.assertEqual(len(ui.options),1)
            self.assertEqual(model.call_args.args[2]["左文"],selected)
            self.assertEqual(model.call_args.args[2]["右文"],"")
            self.assertEqual(ui.preview,selected.replace("ofice","office"))
            app.pool.finish(); ui.observe(state)
            ui.click(ui.options[1].label)
            app.pool.finish(); ui.observe(state)
            self.assertEqual(ui.partial_notice,"后续检查未完成")
            self.assertEqual(ui.preview,selected.replace("Febuary","February"))
            ui.click("重选")
            ui.click("检查错字")
            cancel=ui.cancel
            ui.dismiss()
            self.assertTrue(cancel.is_set())
            self.assertIsNone(ui.job)

    def test_protected_first_result_stops_next_round(self):
        ui,state,app=self.setup_ui("电脑的银盘")
        app.terms.remember("银盘阵列")
        app.desktop.selection_context.return_value=(Mock(),"","阵列。")
        with patch("microsoft_pinyin.iterative_review.structured",
                   return_value={"edits":[{"from":"银盘","to":"硬盘","occurrence":1}]}):
            ui.click("检查错字")
            app.pool.finish(); ui.observe(state)
        self.assertEqual(ui.options,[])
        self.assertIsNone(ui.job)
        self.assertEqual(app.pool.tasks,[])

    def test_quantity_guard_before_preview_and_adoption(self):
        ui,state,app=self.setup_ui("μs")
        app.desktop.selection_context.return_value=(Mock(),"曝光为 50 ","。")
        ui.job=Future()
        ui.job.set_result("ms")
        ui.observe(state)
        self.assertEqual(ui.phase,"notice")
        self.assertFalse(ui.preview)
        ui.preview="ms"
        ui.click("采用")
        app.desktop.replace_selection.assert_not_called()
        self.assertFalse(ui.preview)
        ui.preview="μs 左右"
        ui.click("采用")
        app.desktop.replace_selection.assert_called_once_with(state,"μs 左右")

    def setup_ui(self,text):
        app=Mock(terms=TermBook(None),pool=Queue(),settings={"selection_strategy":ITERATIVE})
        app.native.find.return_value=False
        state=SelectedText(7,(5,),(0,0,10,15),text,Mock())
        state.span.CompareEndpoints.return_value=0
        app.desktop.snapshot.return_value=state
        app.desktop.selection_context.return_value=(Mock(),"","")
        tools=SelectionTools(app)
        tools.target=state
        return tools,state,app


if __name__=="__main__": unittest.main()
