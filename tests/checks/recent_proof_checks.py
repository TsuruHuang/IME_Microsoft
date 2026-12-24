"""Deterministic checks for edit bounds, dwell scheduling and invalidation."""
from concurrent.futures import Future
from dataclasses import replace
from itertools import product
from pathlib import Path
import sys
import threading
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from microsoft_pinyin import __main__ as main
from microsoft_pinyin.desktop import Caret
from microsoft_pinyin.proofread import proposal
from microsoft_pinyin.recent_proof import RecentReview, automatic_passage, inserted_length, recent_suffix


class RecentChecks(unittest.TestCase):
    def test_edit_boundaries(self):
        self.assertEqual(inserted_length("电脑的银盘","电脑的银盘阵列"),2)
        self.assertIn("银盘",recent_suffix("电脑的银盘阵列",2))
        self.assertEqual(inserted_length("电脑的yinpan","电脑的银盘"),2)
        old = "12345678" * 32
        self.assertEqual(inserted_length(old,old[2:]+"阵列"),2)
        self.assertLessEqual(len(recent_suffix("前文"*100+"检查设备",200)),14)
        self.assertTrue(recent_suffix("这里需要检查 configuration",2).endswith("configuration"))
        self.assertEqual(len(automatic_passage("最近"*150,"右文")),160)
        self.assertEqual(automatic_passage("前一句。新句子","只读右文"),"新句子")

    def test_first_and_buffered_quick_use_one_request(self):
        left="甲方登记，乙方登记。"
        rows=[proposal(left,"",left,left.replace(w,"丙方")) for w in ("甲方","乙方")]
        review=RecentReview(Mock(proof_chat=True),left,"只读右文",len(left),None,"快速",lambda r:False)
        with patch("microsoft_pinyin.recent_proof.proof_options",return_value=rows) as infer:
            self.assertEqual(review.initial(None),rows[:1])
            self.assertEqual(review.further(None),rows)
        infer.assert_called_once()

    def test_terms_and_outside_quote(self):
        left="前文“"+"请认真核对"*5+"电脑的银盘阵列"
        review=RecentReview(Mock(),left,"”",2,None,"平衡",lambda r:False)
        edit=proposal(left,"”",left,left.replace("银盘","硬盘"))
        self.assertFalse(review.allowed(edit))
        review=RecentReview(Mock(),"电脑的银盘阵列","",2,None,"平衡",lambda r:True)
        self.assertEqual(review.initial(None),[])
        review.backend.backend.continuation_score.assert_not_called()

    def app(self):
        state=Caret(11,(1,), (12,30,2,18),"请核对文档。","", "",False)
        app=main.Companion.__new__(main.Companion)
        app.diagnostics=main.deque(maxlen=48)
        app.app_identity=None
        app.disabled_here=set()
        app.undo=app.writeback=None
        app.job_started=app.scheduled_at=0
        app.settings=dict(enabled=True,learn_terms=False,keys=[],proofread=True,
                          proof_strategy="平衡",proof_dwell_ms=800,protect_term_across_caret=True)
        app.check_loading=Mock()
        app.desktop=Mock()
        app.edit_events=Mock()
        app.edit_events.confirms.return_value=False
        app.await_insert_until=0
        app.desktop.snapshot.return_value=state
        app.layout_dirty=app.native_open=False
        app.activity_guard=True
        app.native=Mock()
        app.native.find.return_value=False
        app.selection=Mock(target=None,verification=None)
        app.last=state
        app.pending=app.unsettled_insert=app.visible=app.proof_notice=None
        app.raw_rows=[]
        app.prediction_timer=main.RowTimer()
        app.proof_timer=main.RowTimer()
        app.preedit=app.reading=None
        app.job=app.generation=1
        app.job_kind="proof"
        app.handled=True
        app.expand_at=app.check_at=app.due=0
        app.review=Mock(expand=True)
        app.future=Future()
        app.future.set_result(["synthetic"])
        app.backend=Mock()
        app.engine=Mock(vocabulary=frozenset())
        app.pool=Mock()
        app.cancel_prediction=threading.Event()
        app.show_corrections=Mock()
        app.hide=Mock()
        return app

    def test_truncated_chat_reports_incomplete_across_strategies(self):
        backend = Mock(proof_chat=True, proof_score=True)
        backend.request.return_value = {"choices":[{"finish_reason":"length","message":{"content":'{"edits":[]}'}}]}
        for strategy in ("快速","平衡","充分复核"):
            with self.subTest(strategy=strategy), self.assertRaises(main.IncompleteGeneration):
                RecentReview(backend, "A nice day.", "", 11, None, strategy, lambda r:False).initial(None)
        app = self.app()
        app.future = Future()
        app.future.set_exception(main.IncompleteGeneration("模型输出达到长度上限"))
        app.show_proof_notice = Mock()
        app.tray = Mock()
        app.tick()
        app.show_proof_notice.assert_called_once_with(app.last, "模型输出达到长度上限")
        self.assertIsNone(app.review)

    def test_verified_writeback_never_resends_after_late_read(self):
        for sent in (True, False):
            for outcome in ("applied", "unchanged", "focus"):
                with self.subTest(sent=sent,outcome=outcome):
                    app = self.app()
                    app.future = None
                    before = app.last
                    after = replace(before, left="请核对文件。")
                    edit = proposal(before.left, "", before.left, after.left)
                    app.pending = ((before, edit), 102, None)
                    app.terms = Mock()
                    app.terms.protects.return_value = False
                    app.desktop.replace_prefix.return_value = sent
                    app.tray = app.schedule = Mock()
                    app.show_proof_notice = Mock()
                    with patch.object(main.api, "GetAsyncKeyState", return_value=0), patch.object(main.time, "monotonic",return_value=100):
                        app.accept(before, 100)
                    self.assertIsNotNone(app.writeback)
                    result = {"applied":after, "unchanged":before,"focus":replace(after,control=(8,))}[outcome]
                    app.check_writeback(result, 101)
                    self.assertIsNone(app.writeback)
                    app.desktop.replace_prefix.assert_called_once()
                    self.assertEqual(app.diagnostics[-1][1], {"applied":"已读回修改","unchanged":"原文未变","focus":"未能确认"}[outcome])
                    self.assertEqual(app.show_proof_notice.called, outcome=="unchanged")

    def test_undo_requires_verified_caret_and_expires_on_reset(self):
        app = self.app()
        app.settings["undo_key"]="Ctrl+Alt+Backspace"
        app.window=1
        app.future=None
        state=replace(app.last,left="车辆制动后自动保存")
        edit=main.Correction("纠错","自动","纠错",prefix="制动",trailing="保存")
        with patch.object(main.gui,"RegisterHotKey") as register, patch.object(main.gui,"UnregisterHotKey") as release:
            app.remember_undo(replace(state,tail_distance=None),edit)
            register.assert_not_called()
            app.remember_undo(state,edit)
            old,inverse,binding=app.undo
            self.assertEqual((old,inverse.prefix,inverse.insert,inverse.trailing),(state,"自动","制动","保存"))
            self.assertEqual(binding,(3,8))
            app.reset()
            release.assert_called_once_with(1,main.UNDO_ID)
            self.assertIsNone(app.undo)
            app.pending=((old,inverse),102,binding)
            app.accept(replace(state,control=(9,)),100)
            app.desktop.replace_prefix.assert_not_called()

    def test_recent_occurrences_follow_caret_and_remain_independent(self):
        for added in (2, 9):
            text = "车辆制动后制动保存"
            review = RecentReview(Mock(), text, "", added, None, "平衡", lambda row: False)
            self.assertEqual([site[0] for site in review.nearby_words()], [5,2])
            edit = proposal(text, "", text, text.replace("制动","自动",1))
            with patch.object(review, "verify_word",side_effect=[None,edit]) as verify, patch.object(review,"context_supports",return_value=True):
                self.assertEqual(review.initial(None)[0].trailing,edit.trailing)
                self.assertEqual(verify.call_count,2)

    def test_per_app_controls_are_independent(self):
        for skip_word,skip_proof,skip_learning in product((False,True), repeat=3):
            app=self.app()
            app.drafts=Mock()
            app.future=app.review=None
            app.settings.update(keys=["Ctrl+1"], learn_terms=True, delay_ms=100, proof_delay_ms=200,
                                no_prediction_apps=["fixture.exe"] if skip_word else [],
                                no_proof_apps=["fixture.exe"] if skip_proof else [],
                                no_learning_apps=["fixture.exe"] if skip_learning else [])
            app.terms=Mock(error="skip idle job")
            with patch.object(main.win32process,"GetWindowThreadProcessId",return_value=(1,2)), patch.object(
                    main,"executable_name",return_value="fixture.exe"):
                app.desktop.snapshot.return_value=replace(app.last,left=app.last.left+"测试")
                app.tick()
                self.assertEqual(app.handled,skip_word)
                self.assertEqual(bool(app.check_at),not skip_proof)
                self.assertEqual(app.drafts.observe.called,not skip_learning)
            with patch.object(main.win32process,"GetWindowThreadProcessId",return_value=(3,4)), patch.object(
                    main,"executable_name",return_value="other.exe"):
                app.update_app(replace(app.last,window=2))
                self.assertFalse(app.disabled_here)

    def test_hidden_predictions_do_not_compete_for_the_model(self):
        app = self.app()
        app.settings.update(keys=["Ctrl+1"], prediction_auto_hide=True, prediction_hide_seconds=0,
                            delay_ms=0, proof_delay_ms=0)
        app.schedule(10)
        self.assertTrue(app.handled)
        self.assertEqual(app.check_at,10)

    def test_only_final_empty_result_reports_completion(self):
        app=self.app()
        app.explicit_request=True
        app.show_proof_notice=Mock()
        app.future=Future()
        app.future.set_result([])
        app.tick()
        app.show_proof_notice.assert_not_called()
        app.job_kind="further"
        app.expand_at=0
        app.future=Future()
        app.future.set_result([])
        app.tick()
        app.show_proof_notice.assert_called_once_with(app.last,"本次没有修改建议")

    def test_finished_failed_and_superseded_proof_are_distinct(self):
        for result,notice in (([], "本次没有修改建议"), (RuntimeError("offline"),"本次校对未完成"),
                              (InterruptedError("cancelled"),None)):
            with self.subTest(result=result):
                app=self.app()
                app.explicit_request=True
                app.review.expand=False
                app.show_proof_notice=Mock()
                app.tray=Mock()
                app.future=Future()
                if isinstance(result,Exception): app.future.set_exception(result)
                else: app.future.set_result(result)
                app.tick()
                if notice: app.show_proof_notice.assert_called_once_with(app.last,notice)
                else: app.show_proof_notice.assert_not_called()
        app=self.app()
        app.show_proof_notice=Mock()
        app.reset()
        app.tick()
        app.show_proof_notice.assert_not_called()

    def test_notice_expiry_keeps_predictions(self):
        app=self.app()
        app.future=None
        app.review=None
        app.proof_notice="本次没有修改建议"
        app.proof_timer.update((app.proof_notice,),2,40)
        app.visible=app.last,["continuation"]
        app.raw_rows=app.visible[1]
        app.show=Mock()
        with patch.object(main.time,"monotonic",return_value=42):
            app.tick()
        app.show.assert_called_once_with(app.last,app.raw_rows)
        app.hide.assert_not_called()
        self.assertTrue(app.proof_timer.expired)
        self.assertFalse(app.prediction_timer.expired)

    def test_late_chromium_baseline_needs_confirmed_insert_and_never_learns_it(self):
        for confirmed in (False,True):
            with self.subTest(confirmed=confirmed):
                app=self.app()
                app.desktop.snapshot.return_value=replace(app.last,chromium=True)
                app.last=app.future=app.review=None
                app.settings.update(learn_terms=True,delay_ms=100,proof_delay_ms=0)
                app.terms=Mock(error="skip idle learning")
                app.drafts=Mock()
                app.schedule=Mock()
                app.edit_events.confirms.return_value=confirmed
                app.tick()
                app.schedule.assert_not_called()
                app.tick()
                app.tick()
                self.assertEqual(app.schedule.call_count,int(confirmed))
                app.drafts.observe.assert_called_once()
                self.assertFalse(app.drafts.observe.call_args.args[2])

    def test_clean_unexamined_text_alone_does_not_trigger_a_second_request(self):
        review=RecentReview(Mock(),"Please read the document","",4,None,"平衡",lambda r:False)
        review.expand=True
        words={"please","read","the","document"}
        self.assertFalse(main.needs_further(review,[],words))
        self.assertTrue(main.needs_further(review,[],words-{"document"}))

    def test_native_picker_closes_before_inline_text_is_converted(self):
        for outcome in ("convert", "no baseline", "cancel", "literal", "other editor"):
            with self.subTest(outcome=outcome), patch.object(main.time,"monotonic",return_value=100) as clock:
                app=self.app()
                base=replace(app.last,chromium=True,left="请记录",right="。")
                inline=replace(base,left=base.left+"shu'ju")
                app.last=None if outcome=="no baseline" else base
                app.future=app.review=None
                app.settings.update(proofread=False,learn_terms=False)
                app.schedule=Mock()
                app.native.find.return_value=True
                app.desktop.snapshot.return_value=inline
                app.tick()
                app.native.find.return_value=False
                clock.return_value=100.08
                app.tick()
                app.schedule.assert_not_called()
                if outcome=="literal":
                    clock.return_value=101
                else:
                    app.desktop.snapshot.return_value={
                        "convert":replace(base,left=base.left+"数据"),
                        "no baseline":replace(base,left=base.left+"数据"),
                        "cancel":base, "other editor":replace(base,control=(7,),left=base.left+"数据"),
                    }[outcome]
                app.tick()
                if outcome in ("convert","no baseline"):
                    app.schedule.assert_called_once_with(clock.return_value,2)
                elif outcome=="literal":
                    app.schedule.assert_called_once_with(clock.return_value,6)
                else:
                    app.schedule.assert_not_called()

    def test_dwell_starts_on_display_and_runs_once(self):
        app=self.app()
        with patch.object(main.time,"monotonic",return_value=100) as clock:
            app.tick()
            app.show_corrections.assert_called_once()
            clock.return_value=100.79
            app.tick()
            app.pool.submit.assert_not_called()
            clock.return_value=100.81
            app.tick()
            app.pool.submit.assert_called_once_with(app.review.further,app.cancel_prediction)
            self.assertEqual(app.expand_at,0)

    def test_dismiss_focus_and_stale_worker(self):
        for event in ("dismiss","focus","old_result"):
            with self.subTest(event=event):
                app=self.app()
                if event=="old_result":
                    app.reset()
                    app.tick()
                    app.show_corrections.assert_not_called()
                else:
                    app.tick()
                    self.assertGreater(app.expand_at,0)
                    if event=="focus":
                        app.desktop.snapshot.return_value=None
                        app.tick()
                    else:
                        app.reset()
                app.tick()
                self.assertIsNone(app.review)
                self.assertEqual(app.expand_at,0)
                app.pool.submit.assert_not_called()

    def test_next_commit_supersedes_pending_expansion_in_middle(self):
        app=self.app()
        app.last=replace(app.last,left="清单记着电脑的银盘",right="还没有更换。")
        app.desktop.snapshot.return_value=app.last
        app.settings.update(delay_ms=100,proof_delay_ms=0)
        app.terms=Mock()
        app.tick()
        app.desktop.snapshot.return_value=replace(app.last,left=app.last.left+"阵列")
        app.tick()
        self.assertEqual(app.added,2)
        self.assertEqual(app.generation,2)
        self.assertEqual(app.expand_at,0)
        self.assertEqual(app.review.right,"还没有更换。")
        self.assertIn("银盘",app.review.recent)
        app.pool.submit.assert_called_once_with(main.initial_review,app.review,app.engine.vocabulary,app.cancel_prediction)

    def test_failed_continuation_leaves_dwell_active(self):
        app=self.app()
        app.tray=Mock()
        app.tick()
        deadline=app.expand_at
        app.job_kind="continue"
        app.future=Future()
        app.future.set_exception(RuntimeError("test"))
        app.tick()
        self.assertIsNotNone(app.review)
        self.assertEqual(app.expand_at,deadline)

    def test_dwell_tradeoff_for_seven_tenths_pause(self):
        for dwell, started in ((600,True),(800,False),(1000,False),(5000,False)):
            with self.subTest(dwell=dwell), patch.object(main.time,"monotonic",return_value=10) as clock:
                app=self.app()
                app.settings["proof_dwell_ms"]=dwell
                app.tick()
                clock.return_value=10.7
                app.tick()
                self.assertEqual(app.pool.submit.called,started)
                app.reset()
                self.assertEqual(app.expand_at,0)

    def test_zero_dispatches_after_display_in_same_tick(self):
        app=self.app()
        app.settings["proof_dwell_ms"]=0
        with patch.object(main.time,"monotonic",return_value=42):
            app.pool.submit.side_effect=lambda *_: app.show_corrections.assert_called_once()
            app.tick()
        app.pool.submit.assert_called_once_with(app.review.further,app.cancel_prediction)

    def test_dwell_migration_and_round_trip(self):
        prefs=main.preferences
        with tempfile.TemporaryDirectory() as folder, patch.object(prefs,"PREFS",Path(folder)/"prefs.json"):
            for stored, expected in (({},800),({"proof_dwell_ms":0},0),({"proof_dwell_ms":2350},2350),
                                    ({"proof_dwell_ms":5000},5000),({"proof_dwell_ms":-1},800)):
                prefs.save(dict(stored,proof_delay_ms=125))
                settings=prefs.load()
                self.assertEqual((settings["proof_dwell_ms"],settings["proof_delay_ms"]),(expected,125))

    def test_all_zero_timer_combinations_round_trip(self):
        prefs=main.preferences
        keys=("delay_ms","proof_delay_ms","proof_dwell_ms")
        with tempfile.TemporaryDirectory() as folder, patch.object(prefs,"PREFS",Path(folder)/"prefs.json"):
            for timers in product((100,0),(200,0),(800,0)):
                prefs.save(dict(zip(keys,timers)))
                loaded=prefs.load()
                self.assertEqual(tuple(loaded[key] for key in keys),timers)

    def test_row_display_preferences_migrate_and_round_trip(self):
        prefs=main.preferences
        flags=("prediction_auto_hide","proof_auto_hide")
        durations=("prediction_hide_seconds","proof_hide_seconds")
        names=flags+durations
        with tempfile.TemporaryDirectory() as folder, patch.object(prefs,"PREFS",Path(folder)/"prefs.json"):
            prefs.save({"proof_dwell_ms":0})
            loaded=prefs.load()
            self.assertEqual(tuple(loaded[name] for name in names),(False,False,5,2))
            prefs.save(dict(zip(names,("false",1,-1,3601))))
            loaded=prefs.load()
            self.assertEqual(tuple(loaded[name] for name in names),(False,False,5,2))
            for options in product((False,True),repeat=2):
                saved=(*options,0,3600)
                prefs.save(dict(zip(names,saved),proof_dwell_ms=0))
                loaded=prefs.load()
                self.assertEqual(tuple(loaded[name] for name in names),saved)
                self.assertEqual(loaded["proof_dwell_ms"],0)

    def test_zero_respects_already_due_prediction(self):
        app=self.app()
        app.settings.update(proof_dwell_ms=0,punctuation=False)
        app.handled=False
        app.terms=Mock()
        app.terms.completion.return_value=app.engine.completion.return_value=None
        prediction=Future()
        app.pool.submit.return_value=prediction
        with patch.object(main.time,"monotonic",return_value=42):
            app.tick()
            self.assertEqual(app.job_kind,"continue")
            self.assertEqual(app.expand_at,42)
            prediction.set_result([])
            app.tick()
        self.assertEqual(app.job_kind,"further")
        self.assertEqual(app.pool.submit.call_count,2)


if __name__=="__main__":
    unittest.main()
