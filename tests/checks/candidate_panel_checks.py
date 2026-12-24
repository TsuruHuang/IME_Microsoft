"""Measure the native panel offscreen, including growth near the edges of a monitor."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

import win32con as k
import win32gui as gui

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from microsoft_pinyin.continuation import Suggestion
from microsoft_pinyin.__main__ import Companion, CORRECT_ID, DISMISS_ID
from microsoft_pinyin.desktop import Caret
from microsoft_pinyin.panel import CandidatePanel, RowTimer, item_key
from microsoft_pinyin.proofread import Correction


class PanelChecks(unittest.TestCase):
    def setUp(self):
        self.window=gui.CreateWindowEx(0,"STATIC","候选布局测试",k.WS_POPUP,0,0,1,1,0,0,0,None)
        self.panel=CandidatePanel(self.window,dict(panel_width=360,row_height=36,cell_width=74))
        self.words=[Suggestion(ch,ch,"AI") for ch in "甲乙丙丁戊己庚"]
        self.edits=[Correction("纠错  原词 → 新词","新词","纠错",prefix="原词",trailing=s)
                    for s in ("原词待查。","待查。","。")]

    def tearDown(self):
        self.panel.close()
        gui.DestroyWindow(self.window)

    def positions(self, rows, notice=""):
        with patch.object(gui,"SetWindowPos") as position:
            self.panel.layout(self.state,rows,["点击"]*len(rows),False,notice=notice)
        _,_,x,y,w,h,_=position.call_args.args
        left,top,right,bottom=self.work
        self.assertTrue(left<=x<x+w<=right and top<=y<y+h<=bottom,(x,y,w,h))
        bounds={}
        for i,((a,b,t,*_),r) in enumerate(zip(self.panel.cells,rows)):
            self.assertEqual(self.panel.hit((a+b)//2,t+self.panel.row_height//2),i)
            bounds[item_key(r)]=(x+a,y+t,x+b,y+t+self.panel.row_height)
        if notice:
            a,t,b,u=self.panel.notice_rect
            self.assertEqual(self.panel.hit((a+b)//2,(t+u)//2),-1)
            self.notice_origin=(x+a,y+t)
        return bounds

    def test_existing_rectangles_survive_all_arrival_orders_and_wrapping(self):
        self.work=(-1200,-100,80,980)
        for dpi in (96,144,192):
            for x,y in ((-1195,-95),(78,970),(-1100,880),(65,30)):
                with self.subTest(dpi=dpi,x=x,y=y), patch("microsoft_pinyin.panel.monitor_metrics",return_value=(dpi,self.work)):
                    self.state=Caret(1,(1,),(x,y,2,24),"合成文本","", "",False)
                    for first in (self.edits[:1],self.words):
                        self.panel.placement=None
                        seen={}
                        for rows in (first,self.words+self.edits[:1],self.words+self.edits):
                            for key,rect in self.positions(rows).items():
                                self.assertEqual(seen.setdefault(key,rect),rect)

    def test_notice_is_passive_alone_and_keeps_word_targets_on_expiry(self):
        self.work=(0,0,1280,720)
        for x,y in ((12,18),(1279,700)):
            with patch("microsoft_pinyin.panel.monitor_metrics",return_value=(144,self.work)):
                self.state=Caret(1,(1,),(x,y,1,20),"合成文本","", "",False)
                self.positions([],notice="本次没有修改建议")
                origin=self.notice_origin
                self.assertFalse(self.panel.cells)
                before=self.positions(self.words,notice="本次没有修改建议")
                self.assertEqual(self.notice_origin,origin)
                self.assertEqual(self.positions(self.words),before)
                self.panel.layout(self.state,[],[],False)
                self.assertFalse(self.panel.cells or self.panel.slots or self.panel.notice)

    def companion(self):
        app=Companion.__new__(Companion)
        app.window,app.panel,app.taskbar=self.window,self.panel,-1
        app.settings=dict(self.panel.settings,keys=["Ctrl+1","","Ctrl+3"],correct_key="Ctrl+Y",
                          other_correct_keys=["Ctrl+F9",""],top_row=True,probabilities=False,dismiss="Esc",
                          prediction_auto_hide=False,proof_auto_hide=False,prediction_hide_seconds=3,proof_hide_seconds=2)
        app.proof_notice=app.visible=None
        app.raw_rows=[]
        app.proof_timer=RowTimer()
        app.prediction_timer=RowTimer()
        app.bindings={}
        app.native=Mock()
        app.native.find.return_value=False
        app.reset=Mock()
        return app

    def test_key_bindings_follow_the_logical_choice_when_the_first_row_is_a_correction(self):
        app=self.companion()
        state=Caret(self.window,(2,),(15,24,1,18),"合成文本","", "",False)
        with patch.object(gui,"GetForegroundWindow",return_value=self.window), patch.object(gui,"RegisterHotKey"), \
                patch.object(gui,"UnregisterHotKey"), patch.object(gui,"SetWindowPos"):
            app.show(state,self.edits[:1])
            app.show(state,self.words[:3]+self.edits[:2])
            self.assertEqual(app.visible[1],[self.words[0],self.words[2],*self.edits[:2]])
            self.assertLess(self.panel.cells[2][2],self.panel.cells[0][2])
            for key_id,row in ((1,self.words[0]),(11,self.words[2]),(CORRECT_ID,self.edits[0]),(CORRECT_ID+1,self.edits[1])):
                app.message(self.window,k.WM_HOTKEY,key_id,0)
                self.assertEqual(app.pending[0],(state,row))

    def test_row_expiry_keeps_other_shortcuts_and_only_new_choices_reopen(self):
        app=self.companion()
        state=Caret(self.window,(2,),(15,24,1,18),"合成文本","", "",False)
        app.settings.update(proof_auto_hide=True,prediction_auto_hide=True)
        with patch("microsoft_pinyin.__main__.time.monotonic",return_value=10) as clock, \
                patch.object(gui,"GetForegroundWindow",return_value=self.window), patch.object(gui,"RegisterHotKey"), \
                patch.object(gui,"UnregisterHotKey"), patch.object(gui,"SetWindowPos"):
            app.show(state,self.words[:1]+self.edits[:1])
            clock.return_value=12
            app.show_predictions(state,self.words[:1])
            self.assertEqual(app.visible[1],self.words[:1])
            self.assertNotIn(CORRECT_ID,app.bindings)
            self.assertIn(1,app.bindings)
            app.show_proof_notice(state,"本次没有修改建议")
            self.assertIsNone(app.proof_notice)
            clock.return_value=13
            app.show(state,app.raw_rows)
            self.assertFalse(app.visible or app.bindings)
            app.show(state,self.words[:1]+self.edits[:1])
            self.assertFalse(app.visible)
            app.show(state,self.words[:1]+self.edits[:2])
            self.assertEqual(app.visible[1],self.edits[:2])
            self.assertIn(CORRECT_ID,app.bindings)
            self.assertNotIn(1,app.bindings)

    def test_passive_notice_can_be_dismissed_and_zero_is_independent(self):
        state=Caret(self.window,(2,),(15,24,1,18),"合成文本","", "",False)
        with patch("microsoft_pinyin.__main__.time.monotonic",return_value=10) as clock, \
                patch.object(gui,"GetForegroundWindow",return_value=self.window), patch.object(gui,"RegisterHotKey"), \
                patch.object(gui,"UnregisterHotKey"), patch.object(gui,"SetWindowPos"):
            for proof_on in (False,True):
                for words_on in (False,True):
                    app=self.companion()
                    app.settings.update(proof_auto_hide=proof_on,proof_hide_seconds=0,
                                        prediction_auto_hide=words_on,prediction_hide_seconds=0)
                    clock.return_value=10
                    app.show_predictions(state,self.words[:1])
                    app.show_proof_notice(state,"本次没有修改建议")
                    clock.return_value=7200
                    app.show(state,app.raw_rows)
                    self.assertEqual(bool(app.visible),not (proof_on and words_on))
                    self.assertEqual(1 in app.bindings,not words_on)
                    self.assertEqual(CORRECT_ID in app.bindings,False)
                    self.assertEqual(DISMISS_ID in app.bindings,bool(app.visible))
                    if app.visible:
                        self.assertEqual(bool(self.panel.notice),not proof_on)


if __name__=="__main__":
    unittest.main()
