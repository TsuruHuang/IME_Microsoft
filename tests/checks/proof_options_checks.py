"""Model-independent checks for migration, ranking, exact offsets and cancellation."""
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch, Mock

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from microsoft_pinyin import preferences
from microsoft_pinyin.proof_options import proof_options, revised, probe, lookup
from microsoft_pinyin.proofread import proposal

class Checks(unittest.TestCase):
    def test_context_scores_evaluate_their_prefix_independently(self):
        from microsoft_pinyin.backend import Backend
        backend=Backend.__new__(Backend)
        backend.request=Mock(return_value={"content":"ok","completion_probabilities":[{"bytes":[111,107],"logprob":-2.0}]})
        self.assertEqual(backend.continuation_score("a prefix","ok",None),-2.0)
        self.assertIs(backend.request.call_args.args[1]["cache_prompt"],False)
        backend.complete("another prefix")
        self.assertIs(backend.request.call_args.args[1]["cache_prompt"],True)

    def test_settings_distinguish_current_and_historical_model_evidence(self):
        import json
        from microsoft_pinyin import proof_profile
        with tempfile.TemporaryDirectory() as folder, patch.object(proof_profile,"ROOT",Path(folder)):
            root=Path(folder)
            (root/"microsoft_pinyin").mkdir()
            source=root/"microsoft_pinyin"/"backend.py"
            source.write_text("first",encoding="utf8")
            model=root/"fixture.gguf"
            model.write_bytes(b"fixture")
            profile={"平衡":{"n":20}}
            run={"source":{"backend.py":proof_profile.digest(source)},"models":{"current":profile},
                 "historical":[{"models":{"older":profile}}]}
            (root/"proof-model-profiles.json").write_text(json.dumps(run),encoding="utf8")
            with patch.object(proof_profile,"model_digest",return_value="current"):
                self.assertEqual(proof_profile.measured(model),profile)
            with patch.object(proof_profile,"model_digest",return_value="older"):
                self.assertTrue(proof_profile.measured(model)["平衡"]["historical"])
                source.write_text("changed",encoding="utf8")
                self.assertEqual(proof_profile.measured(model),{})

    def test_repeat_offsets_reject_invalid_rows_and_deduplicate(self):
        text="甲项待查。甲项待查。"
        raw={"edits":[{"from":"甲项","to":"乙项","occurrence":2},
                      {"from":"甲项","to":"乙项","occurrence":2},
                      {"from":"甲项","to":"丁项","occurrence":3}]}
        with patch("microsoft_pinyin.proof_options.structured",return_value=raw):
            rows=proof_options(Mock(proof_chat=True),text,"",None,strategy="快速",selection=True)
        self.assertEqual([revised(text,r) for r in rows],["甲项待查。乙项待查。"])
        self.assertIn("第2处",rows[0].label)

    def test_three_different_positions_before_a_repeated_word(self):
        text="电脑的银盘阵列 这句话还是不会触发制动修改机制，这个制动也是。"
        sites=lookup(text,"","",None)
        self.assertEqual(len(sites),3)
        self.assertEqual({w for _,w,_ in sites},{"触发","制动","银盘"})
        self.assertIn((text.index("制动"),"制动"),[(p,w) for p,w,_ in sites])
        self.assertTrue(all(text[p:p+len(w)]==w for p,w,_ in sites))

    def test_quoted_locations_leave_room_for_other_words(self):
        draft="引用“银盘阵列”后，请检查制动更新。"
        sites=lookup(draft,"","",None)
        self.assertFalse(any(start<draft.index("”") and start+len(word)>draft.index("“") for start,word,_ in sites))
        self.assertIn((draft.index("制动"),"制动"),[(pos,word) for pos,word,_ in sites])

    def test_conservative_recovery_compares_the_whole_draft(self):
        draft="甲方检查线路，乙方检查温度。"
        sites=[(draft.index(w),w,[alt]) for w,alt in (("线路","电路"),("温度","湿度"))]
        seen=[]
        def cloze(backend,instruction,text,limit,cancel):
            masked,options=text.split("\n备选词：")
            seen.append(masked)
            return options.split("、")[1]
        backend=Mock(proof_chat=True,proof_score=True)
        backend.continuation_score.return_value=-1
        with patch("microsoft_pinyin.proof_options.jieba.get_FREQ",return_value=100), patch(
                "microsoft_pinyin.proof_options.lookup",return_value=sites), patch(
                "microsoft_pinyin.proof_options.check_text",return_value=None), patch(
                "microsoft_pinyin.proof_options.score_gain",return_value=10), patch(
                "microsoft_pinyin.proof_options.generate",side_effect=cloze):
            edits=proof_options(backend,draft,"",None)
        self.assertEqual(set(seen),{draft.replace(w,"____") for _,w,_ in sites})
        self.assertEqual({revised(draft,e) for e in edits},{draft.replace(w,opts[0]) for _,w,opts in sites})

    def test_single_character_disagreement_does_not_become_an_automatic_suggestion(self):
        draft="他走的快。"
        backend=Mock(proof_chat=True,proof_score=True)
        backend.continuation_score.return_value=-1
        with patch("microsoft_pinyin.proof_options.lookup",return_value=[(2,"的",["得"])]), patch(
                "microsoft_pinyin.proof_options.check_text",return_value=None), patch(
                "microsoft_pinyin.proof_options.score_gain",return_value=12), patch(
                "microsoft_pinyin.proof_options.generate",side_effect=["得","的"]) as cloze:
            self.assertEqual(proof_options(backend,draft,"",None),[])
        self.assertEqual(cloze.call_count,2)

    def test_whole_sentence_can_veto_a_single_character_even_after_cloze_agreement(self):
        draft="这件事我已经向负责人确认过。"
        backend=Mock(proof_chat=True,proof_score=True)
        backend.continuation_score.return_value=-1
        with patch("microsoft_pinyin.proof_options.lookup",return_value=[(2,"事",["是"])]), patch(
                "microsoft_pinyin.proof_options.check_text",return_value=None), patch(
                "microsoft_pinyin.proof_options.score_gain",return_value=12), patch(
                "microsoft_pinyin.proof_options.generate",return_value="是"), patch(
                "microsoft_pinyin.proof_options.sentence_choice",return_value="事") as review:
            self.assertEqual(proof_options(backend,draft,"",None),[])
        review.assert_called_once_with(backend,"这件","我已经向负责人确认过。",["事","是"],None)

    def test_application_names_normalize_and_reject_paths(self):
        self.assertEqual(preferences.app_names(["  Chrome.EXE","chrome.exe","", "My Editor.exe"]),
                         ["chrome.exe","my editor.exe"])
        with self.assertRaises(ValueError):
            preferences.app_names(["folder/editor.exe"])

    def test_invalid_profile_and_missing_external_resources(self):
        from microsoft_pinyin.engine import Engine
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(preferences, "PREFS", root/"prefs.json"):
                preferences.PREFS.write_bytes(b'{"keys":')
                notes=[]
                saved = preferences.load(notes)
                self.assertTrue(notes)
                self.assertEqual(saved["prompt_cache_mb"],512)
                self.assertEqual(preferences.PREFS.read_bytes(), b'{"keys":')
                preferences.save(saved)
                self.assertEqual(next(root.glob("*.invalid")).read_bytes(), b'{"keys":')
                preferences.save({"keys":None,"proof_dwell_ms":0,"prompt_cache_mb":0,
                                  "device":"CPU","no_learning_apps":["Private.exe",None]})
                loaded = preferences.load()
                self.assertEqual(len(loaded["keys"]),9)
                self.assertEqual(loaded["no_learning_apps"],["private.exe"])
                self.assertEqual((loaded["device"],loaded["proof_dwell_ms"]),("CPU",0))
                self.assertEqual(loaded["prompt_cache_mb"],0)
            with patch("microsoft_pinyin.engine.profile_data", return_value=root):
                engine = Engine()
                self.assertEqual(engine.complete("pyto"),"PyTorch")
                self.assertEqual(len(engine.warnings),2)

    def test_model_restarts_if_dead_or_cache_limit_changes(self):
        from microsoft_pinyin import __main__ as main
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory)/"fixture.gguf"
            model.write_bytes(b"GGUF")
            current = {"model":str(model),"device":"CPU","prompt_cache_mb":512}
            for exit_code,cache,restarts in ((1,512,True),(None,512,False),(None,0,True)):
                requested = dict(current,prompt_cache_mb=cache)
                app=Mock(loading=None,settings=current)
                app.backend.model=model
                app.backend.device="CPU"
                app.backend.prompt_cache_mb=512
                app.backend.process.poll.return_value=exit_code
                main.Companion.configure(app,requested)
                self.assertEqual(app.pool.submit.called,restarts)
                self.assertEqual(app.finish_settings.called,not restarts)
                if exit_code is None and restarts:
                    self.assertEqual(app.restore_model,current)

    def test_empty_if_unsupported(self):
        b=Mock(proof_chat=False)
        self.assertEqual(proof_options(b,"句子。","",None),[])
        b.request.assert_not_called()

    def test_capability_failure_preserves_other_capability(self):
        b=Mock()
        b.continuation_score.side_effect=RuntimeError("no scores")
        with patch("microsoft_pinyin.proof_options.structured",return_value={"ids":[]}):
            probe(b,None)
        self.assertTrue(b.proof_chat)
        self.assertFalse(b.proof_score)
        token=threading.Event()
        token.set()
        with patch("microsoft_pinyin.proof_options.structured",side_effect=InterruptedError()):
            with self.assertRaises(InterruptedError): probe(b,token)

    def test_text_only_fallback(self):
        b=Mock(proof_chat=True,proof_score=False)
        draft="Please chek it."
        def response(backend,instruction,data,schema,cancel,limit):
            return {"edits":[{"from":"chek","to":"check","occurrence":1}]} if "draft" in data else {"ids":[0]}
        with patch("microsoft_pinyin.proof_options.structured",side_effect=response):
            for strategy in ("快速","平衡","充分复核"):
                edits=proof_options(b,draft,"",None,strategy=strategy)
                self.assertEqual([revised(draft,r) for r in edits],["Please check it."])
        b.continuation_score.assert_not_called()

    def test_stable_first(self):
        draft="Please chek it."
        edit=proposal(draft,"",draft,"Please check it.")
        first=[]
        with patch("microsoft_pinyin.proof_options.check_text",return_value=edit), patch(
            "microsoft_pinyin.proof_options.structured",return_value={"edits":[]}), patch(
            "microsoft_pinyin.proof_options.score_gain",return_value=4):
            rows=proof_options(Mock(proof_chat=True,proof_score=True),draft,"",None,first_ready=first.append)
        self.assertEqual(first[0][0],rows[0])

    def test_old_profile_and_conflicting_optional_keys(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(preferences,"PREFS",Path(directory)/"prefs.json"):
            preferences.save({"correct_key":"Ctrl+Y","other_correct_keys":["Ctrl+Y","Ctrl+1"]})
            settings=preferences.load()
        self.assertEqual(settings["correct_key"],"Ctrl+Y")
        self.assertEqual(settings["other_correct_keys"],["",""])
        self.assertEqual((settings["proof_strategy"],settings["selection_strategy"]),("平衡","充分复核"))

if __name__=="__main__": unittest.main()

