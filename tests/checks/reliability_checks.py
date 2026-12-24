"""No user content or foreground input. Replay the editor and proof boundaries."""
from dataclasses import replace
from concurrent.futures import Future
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock,patch
import gc
import sys
import threading
import tempfile
import weakref

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
import recent_proof_checks
from microsoft_pinyin import __main__ as main,desktop,proofread,preferences,settings_ui
from microsoft_pinyin.continuation import Suggestion
from microsoft_pinyin.engine import Engine
from microsoft_pinyin.iterative_review import IterativeReview
from microsoft_pinyin.recent_proof import RecentReview
from microsoft_pinyin.terms import DraftWindow


def fixture():
    app=recent_proof_checks.RecentChecks().app()
    app.settings.update(delay_ms=100,proof_delay_ms=200,keys=["F8"],learn_terms=True)
    app.drafts=DraftWindow(30)
    app.recent_preedit=None
    app.future=app.review=None
    app.terms=Mock(error="skip idle jobs")
    return app


class Editing(TestCase):
    def test_focus_swap_before_select(self):
        desk=desktop.Desktop.__new__(desktop.Desktop)
        old=desktop.Caret(2,(3,),(1,1,1,16),"A ofice","","",False)
        desk.snapshot=Mock(return_value=old)
        desk.automation=Mock()
        b=desk.automation.GetFocusedElement.return_value
        b.GetRuntimeId.return_value=(4,)
        with patch.object(desktop,"send") as send:
            self.assertFalse(desk.replace_prefix(old,"ofice","office"))
            b.GetCurrentPattern.assert_not_called()
            send.assert_not_called()

    def test_invalid_focus_during_send(self):
        gui=desktop.win32gui
        hwnd=gui.CreateWindowEx(0,"Static","",main.k.WS_POPUP,0,0,100,40,0,0,0,None)
        self.addCleanup(gui.DestroyWindow,hwnd)
        def close(thread,ref):
            child=gui.CreateWindowEx(0,"Edit","",main.k.WS_CHILD,0,0,60,20,hwnd,0,0,None)
            ref._obj.focus=child
            gui.DestroyWindow(child)
            return True
        with patch.object(gui,"GetForegroundWindow",return_value=hwnd),patch.object(
                desktop.user32,"GetGUIThreadInfo",side_effect=close),patch.object(desktop,"send_keys") as keys:
            self.assertFalse(desktop.send(hwnd,"新增"))
            keys.assert_not_called()

    def test_writeback_checks_absolute_position_and_clipping(self):
        for prefix,head,delta,valid in [("",0,0,True),("多一段",0,0,False),("甲"*251,0,1,True),
                                       ("甲"*251,5,1,True),("甲"*251,5,2,False)]:
            app=fixture()
            old=replace(app.last,left=("甲"*251 if len(prefix)>16 else "")+"ofice",head_distance=head)
            edit=proofread.proposal(old.left,"",old.left,old.left[:-5]+"office")
            app.writeback=old,(old.left[:-5]+"office")[-256:],100,edit
            new=replace(old,left=(prefix+"office")[-256:],head_distance=head+delta)
            app.tray=app.schedule=app.remember_undo=Mock()
            app.check_writeback(new,101)
            self.assertEqual(app.diagnostics[-1][1]=="已读回修改",valid,(prefix,head,delta))
        app=fixture()
        repeated=replace(app.last,left="哈"*256,head_distance=12)
        app.writeback=repeated,repeated.left,100,Suggestion("哈","哈","AI")
        app.show_proof_notice=app.tray=Mock()
        app.check_writeback(repeated,101)
        self.assertEqual(app.diagnostics[-1][1],"原文未变")

    def test_remote_caret_needs_content_anchor(self):
        a=replace(fixture().last,left="甲"*80,right="甲"*64,tail_distance=736)
        b=replace(a,left="乙"*256,right="乙"*64,head_distance=464,tail_distance=96)
        self.assertFalse(main.moved_inside_text(a,b))
        self.assertFalse(main.moved_inside_text(a,b,lambda *_:False))
        self.assertTrue(main.moved_inside_text(a,replace(b,left="甲"*256,right="甲"*64),lambda *_:True))

    def test_restored_draft_and_confirmed_first_input(self):
        for signal,value,expect in [("none","恢复旧稿。",False),("paste","新粘贴。",True),
                                    ("key","A",True),("key","整段恢复的旧稿。",False),("stale","新稿。",False)]:
            app=fixture()
            app.last=replace(app.last,left="")
            app.desktop.snapshot.return_value=replace(app.last,left=value)
            with patch.object(main.time,"monotonic",return_value=100) as clock,patch.object(
                    main.api,"GetAsyncKeyState",side_effect=lambda k:0x8000 if k==17 and signal=="paste" else 0):
                if signal!="none":app.observe_key(ord("V") if signal=="paste" else ord("A"),False)
                if signal=="stale":clock.return_value=102
                app.tick()
                self.assertEqual(bool(app.check_at),expect,signal)
                self.assertEqual(app.drafts.active,value if expect else "",signal)

    def test_learning_requires_local_signal_even_after_first_input(self):
        app=fixture()
        old=app.last
        app.desktop.snapshot.return_value=replace(old,left=old.left+"导入的草稿。")
        app.tick()
        self.assertFalse(app.drafts.samples())
        app.last=replace(old,left="")
        with patch.object(main.api,"GetAsyncKeyState",return_value=0):
            app.observe_key(ord("A"),False)
        app.desktop.snapshot.return_value=replace(app.last,control=(77,),left="A")
        app.tick()
        self.assertFalse(app.drafts.samples())

    def test_choice_key_is_not_typed_content(self):
        app=fixture()
        before=app.last
        after=replace(before,left=before.left+"学")
        app.pending=((before,Suggestion("学","学","AI")),102,None)
        app.desktop.snapshot.return_value=after
        with patch.object(main.time,"monotonic",return_value=100),patch.object(main.api,"GetAsyncKeyState",return_value=0):
            app.observe_key(ord("1"),False)
            app.accept(before,100)
            app.tick()
        self.assertEqual(app.drafts.active,"")
        app.desktop.insert.assert_called_once_with(before,"学")

    def test_automatic_empty_result_is_quiet(self):
        app=fixture()
        app.future=Future()
        app.future.set_result([])
        app.review=Mock(expand=False)
        app.show_proof_notice=Mock()
        app.tick()
        app.show_proof_notice.assert_not_called()

    def test_zero_autohide_allows_explicit_request(self):
        app=fixture()
        app.settings.update(prediction_auto_hide=True,proof_auto_hide=True,prediction_hide_seconds=0,proof_hide_seconds=0)
        app.request_suggestions()
        self.assertFalse(app.handled)
        self.assertTrue(app.check_at)
        self.assertTrue(app.explicit_request)
        app.reset()
        self.assertFalse(app.explicit_request)


class Proposals(TestCase):
    def test_quantity_guard(self):
        for src,changed in [("-5摄氏度","5摄氏度"),("5%","5倍"),("50 μs","50 ms"),("0.02 nm","0.02 mm"),
                            ("低于5度","高于5度"),("A为5克，B为8克","B为5克，A为8克"),
                            ("≥20","≤20"),("1.5倍","1到5倍"),("下降5%","上升5%"),("±5 mm","5 mm")]:
            with self.subTest(src=src),patch.object(proofread,"generate",return_value="数据是"+changed):
                with self.assertRaises(ValueError):proofread.rewrite(None,"数据为"+src,"更清晰",None)
        for src,ok in [("50 μs","50μs"),("-5摄氏度","-5°C"),("≤20","不超过 20"),("5%","5%"),("0.02 nm","0.02 nm")]:
            with patch.object(proofread,"generate",return_value="数据是"+ok):
                self.assertEqual(proofread.rewrite(None,"数据为"+src,"更精简",None),"数据是"+ok)

    def test_mixed_identifiers(self):
        for word in ("OpenAI","API","PyTorch"):
            text="请使用"+word+"处理"
            self.assertIsNone(proofread.proposal(text,"",text,text.replace(word,word.title())))
        e=Engine()
        for l,r in [("data_pyt","_v2"),("pyt","2"),("version12pyt","")]:
            self.assertIsNone(e.completion(l,r))
        self.assertEqual(e.completion("我用pyt","训练").insert,"PyTorch")

    def test_partial_word_uses_one_infill_request(self):
        from microsoft_pinyin.continuation import manual_gap
        with patch("microsoft_pinyin.continuation.suggestions",return_value=[]) as infill,patch(
                "microsoft_pinyin.proof_options.structured") as structured:
            manual_gap(Mock(),"我们使用机器","习模型。",threading.Event(),set())
            infill.assert_called_once()
            structured.assert_not_called()

    def test_optional_pronunciation_filter(self):
        for source,goal,expected in [("延厂","延长",True),("样平","样品",True),("老师","教师",False)]:
            text="请检查"+source+"。"
            runner=IterativeReview(RecentReview(Mock(),text,"",len(text),None,"平衡",lambda _:False),
                                   "",set(),near_sound=True)
            runner.add({"from":source,"to":goal,"occurrence":1})
            self.assertEqual(bool(runner.visible_rows),expected)

    def test_manual_blank_spacing_and_boundaries(self):
        from microsoft_pinyin.continuation import manual_gap
        for left,right,raw,insert in [("We heard the"," barking.",["dog","Dog"],[" dog"]),
                                     ("We heard the "," barking.",["dog"],["dog"]),
                                     ("我们使用机器","习模型。",["学习","机器学习"],["学"]),
                                     ("请拿出","工具。",["工具","[MASK]","答案是：笔"],[])]:
            with patch("microsoft_pinyin.proof_options.structured",return_value={"words":raw}):
                self.assertEqual([x.insert for x in manual_gap(Mock(),left,right,threading.Event())],insert)


class Settings(TestCase):
    def test_companion_saves_lists_with_missing_model(self):
        app=fixture()
        app.settings=preferences.defaults()
        app.settings.update(model="unused-file-missing.gguf")
        app.manual=app.tray=app.panel=app.settings_window=Mock()
        app.loading=app.backend=None
        app.persist=True
        with patch.object(main.preferences,"save") as save:
            app.configure(dict(app.settings,no_learning_apps=["example.exe"]))
            self.assertEqual(save.call_args.args[0]["no_learning_apps"],["example.exe"])
            self.assertIn("模型未加载",app.status)
            save.reset_mock()
            app.configure(dict(app.settings,model="another-missing-file.gguf"))
            save.assert_not_called()

    def test_no_model_can_save_app_lists_and_release_traces(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(settings_ui,"devices",return_value=[]),patch.object(
                settings_ui.messagebox,"showerror") as error:
            cfg=preferences.defaults()
            cfg["model"]=str(Path(tmp)/"missing.gguf")
            store=Mock()
            ui=settings_ui.SettingsWindow(cfg,store)
            ui.root.withdraw()
            ref=weakref.ref(ui)
            try:
                ui.app_lists["no_learning_apps"].set("fixture.exe")
                ui.submit()
                error.assert_not_called()
                self.assertEqual(store.call_args.args[0]["no_learning_apps"],["fixture.exe"])
            finally:ui.root.destroy()
            del ui
            gc.collect()
            self.assertIsNone(ref())

