"""Focused edit ownership, event freshness, and delayed middle-caret regressions."""
from collections import deque
from dataclasses import replace
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from microsoft_pinyin import chromium_edits as ce
from microsoft_pinyin.__main__ import settled_chromium_insert,inserted_at_caret
from microsoft_pinyin.desktop import Caret,uia


class ChromiumChecks(unittest.TestCase):
    def test_hooks_only_run_while_enabled_and_unregister_on_partial_failure(self):
        with patch.object(ce.user32,"SetWinEventHook",side_effect=[7,9,11,0]) as install, \
                patch.object(ce.user32,"UnhookWinEvent") as remove:
            edits=ce.ChromiumEdits(123)
            install.assert_not_called()
            edits.start()
            edits.start()
            self.assertEqual(install.call_count,2)
            edits.close()
            edits.start()
            self.assertEqual(edits.hooks,[])
            self.assertEqual([c.args[0] for c in remove.call_args_list],[7,9,11])

    def test_middle_caret_settles_at_exact_original_suffix(self):
        old=Caret(12,(4,), (10,20,1,18),"左文","保留右文。","",True)
        interim=replace(old,right="新增"+old.right)
        final=replace(old,left=old.left+"新增")
        ready,pending=settled_chromium_insert(old,interim,None,1)
        self.assertFalse(ready)
        self.assertTrue(pending)
        self.assertFalse(inserted_at_caret(interim,final))
        self.assertEqual(settled_chromium_insert(interim,final,pending,1.08),(True,None))
        for wrong in (replace(final,right="另一个右文"),replace(final,control=(8,)),replace(final,composing="pin")):
            self.assertFalse(settled_chromium_insert(interim,wrong,pending,1.09)[0])
        self.assertFalse(settled_chromium_insert(interim,final,pending,2)[0])
        self.assertEqual(settled_chromium_insert(old,replace(old,left="左",right="文"+old.right),None,1),(False,None))

    def test_matching_events_require_the_same_focused_editor(self):
        state=Caret(11,(9,), (10,20,1,18),"输入","", "",True)
        events=ce.ChromiumEdits.__new__(ce.ChromiumEdits)
        events.since=0
        native=Mock(CurrentControlType=uia.UIA_EditControlTypeId,CurrentHasKeyboardFocus=True,CurrentIsPassword=False,CurrentProcessId=51)
        native.GetRuntimeId.return_value=state.control
        editor=Mock(CurrentControlType=uia.UIA_EditControlTypeId,CurrentHasKeyboardFocus=True,CurrentIsPassword=False,CurrentProcessId=51)
        child=Mock(CurrentControlType=50020,CurrentIsPassword=False)
        desk=Mock()
        desk.snapshot.return_value=state
        desk.automation.GetFocusedElement.return_value=native
        desk.automation.CompareElements.side_effect=lambda a,b:a is b
        desk.automation.RawViewWalker.GetParentElement.return_value=editor
        pair=[(1.,11,22,-8,ce.INSERTED),(1.02,11,22,-2,ce.VALUE_CHANGED)]
        with patch.object(ce,"event_element",side_effect=lambda a,w,c:editor if c==-2 else child), \
                patch.object(ce,"bounds",return_value=(0,0,50,50)),patch.object(ce.win32gui,"GetForegroundWindow",return_value=11), \
                patch.object(ce.time,"monotonic",return_value=1.1):
            for records,when,ok in ((pair,1.1,True),(pair[:1],1.1,False),(pair[1:],1.1,False),
                                    (pair+[(1.04,11,22,-8,ce.REMOVED)],1.1,False),(pair,2.,False)):
                events.events=deque(ce.EditEvent(*r) for r in records)
                self.assertEqual(events.confirms(desk,state,when),ok)
            events.events=deque(ce.EditEvent(*r) for r in [(1.,11,22,-8,ce.REMOVED),*pair])
            self.assertFalse(events.confirms(desk,state,1.1,rolling=True))
            events.events=deque(ce.EditEvent(*r) for r in pair)
            self.assertFalse(events.confirms(desk,replace(state,control=(7,)),1.1))
            editor.CurrentIsPassword=True
            self.assertFalse(events.confirms(desk,state,1.1))
            editor.CurrentIsPassword=False
            desk.snapshot.return_value=replace(state,left="changed")
            self.assertFalse(events.confirms(desk,state,1.1))
            desk.snapshot.return_value=state
            desk.automation.RawViewWalker.GetParentElement.return_value=None
            self.assertFalse(events.confirms(desk,state,1.1))

if __name__=="__main__":unittest.main()
