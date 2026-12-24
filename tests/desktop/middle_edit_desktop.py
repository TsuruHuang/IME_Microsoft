"""Read back synthetic middle edits, including physical top-row selection, in Chrome."""
import argparse
from concurrent.futures import Future
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import Mock

import win32api as api
import win32con as k
import win32gui as gui
import win32process

from apps_smoke import run, scan_key
from desktop_smoke import CLASS, ROOT, wait
from microsoft_pinyin.__main__ import inserted_at_caret
from microsoft_pinyin.desktop import SelectedText, send, uia, user32
from microsoft_pinyin.ime_window import NativeCandidates
from microsoft_pinyin.iterative_review import IterativeReview
from microsoft_pinyin.preferences import load
from microsoft_pinyin.proofread import proposal
from microsoft_pinyin.recent_proof import RecentReview
from microsoft_pinyin.selection_tools import SelectionTools
from microsoft_pinyin.terms import DraftWindow, TermBook


def launch(pid, mode):
    cfg = load()
    if args.reliability:
        cfg.update(device="Vulkan0",near_sound=True,manual_gap=True,undo_key="F11")
    path = Path(profile) / "PersonalIME/microsoft-pinyin-companion.json"
    path.parent.mkdir(exist_ok=True)
    cfg.update(enabled=True, learn_terms=False, request_key="Ctrl+Alt+F8" if args.default_key else "F8", proofread=True,
               iterative_proof=True, iterative_prompt="", spelling_filter=True, delay_ms=0, proof_delay_ms=0,
               caret_prediction=True, infill_prediction=True, keys=[f"Ctrl+{i}" for i in range(1,10)],
               correct_key="F9",other_correct_keys=["F10",""],
               no_proof_apps=[],no_prediction_apps=[],prediction_auto_hide=False,proof_auto_hide=False,top_row=True)
    path.write_text(json.dumps(cfg),"utf8")
    command = [str(args.exe)] if args.exe else [sys.executable,"-m","microsoft_pinyin"]
    if args.trace and not args.exe:
        command=[sys.executable,str(Path(__file__).resolve()),"--trace-child",str(args.trace.resolve())]
    return subprocess.Popen(command+["--test-pid",str(pid)],cwd=ROOT,
                            env=dict(os.environ,LOCALAPPDATA=profile)), None


def probe_app(mode,window,strip,field,desk,focused,value,equal,clear,key,expected,initial,trace):
    result = {}
    text = field.GetCurrentPattern(uia.UIA_TextPatternId).QueryInterface(uia.IUIAutomationTextPattern)
    setter = field.GetCurrentPattern(uia.UIA_ValuePatternId).QueryInterface(uia.IUIAutomationValuePattern)
    if not focused():
        assert value() in ("",initial)
        user32.SwitchToThisWindow(window,True)
        wait(lambda:gui.GetForegroundWindow()==window,"foreground after test tray started")
        field.SetFocus()
        wait(focused,"verified original editor after tray startup")
    def at(left,right):
        return wait(lambda:(s:=desk.snapshot()) and s.left==left[-256:] and s.right==right[:64] and s,
                    "caret "+left+"|"+right)
    def fill(left,right=""):
        assert focused()
        if mode=="codex":
            existing=value()
            if existing and existing!=initial:
                assert existing in expected
                clear(existing)
            assert focused() and value() in ("",initial)
            assert send(window,left+right)
            equal(left+right)
        else:
            setter.SetValue(left+right)
        expected.add(left+right)
        key(k.VK_END)
        for _ in right: key(k.VK_LEFT)
        return at(left,right)
    def title():
        return gui.GetWindowText(strip) if gui.IsWindowVisible(strip) else ""
    def request():
        assert focused()
        if not args.default_key:
            key(k.VK_F8)
            return
        api.keybd_event(k.VK_CONTROL,0,0,0)
        api.keybd_event(k.VK_MENU,0,0,0)
        try: key(k.VK_F8)
        finally:
            api.keybd_event(k.VK_MENU,0,k.KEYEVENTF_KEYUP,0)
            api.keybd_event(k.VK_CONTROL,0,k.KEYEVENTF_KEYUP,0)
    def select(start,length):
        r=text.DocumentRange.Clone()
        r.MoveEndpointByRange(1,r,0)
        r.Move(0,start)
        r.MoveEndpointByUnit(1,0,length)
        r.Select()
        return wait(lambda:isinstance((s:=desk.snapshot(True)),SelectedText) and s,"live selection")

    left,right="我在这里","继续输入。"
    if args.long_right:
        right += "请核对相同句子和后面的数字。" * 5
    native=NativeCandidates(desk.automation)
    for attempt in range(2):
        s=fill(left,right)
        x,y,_,h=s.rect
        point=(x+1,y+max(1,h//2))
        assert gui.GetAncestor(gui.WindowFromPoint(point),2)==window
        api.SetCursorPos(point)
        api.mouse_event(k.MOUSEEVENTF_LEFTDOWN,0,0,0,0)
        api.mouse_event(k.MOUSEEVENTF_LEFTUP,0,0,0,0)
        at(left,right)
        for sc in (0x13,0x16,0x14,0x16):
            assert focused()
            scan_key(sc)
            time.sleep(.12)
        if not native.find() and attempt==0:
            key(k.VK_SHIFT)
            continue
        wait(native.find,"native Pinyin")
        assert focused()
        scan_key(0x03)
        wait(lambda:not native.find() and value()!=left+"rutu"+right,"native commit")
        if args.replay_end:
            # Simulate a renderer moving the DOM selection, without any further
            # keyboard/mouse input. This is explicitly a controlled failure.
            assert focused() and value().startswith(left) and value().endswith(right)
            end=text.DocumentRange.Clone()
            end.MoveEndpointByRange(0,end,1)
            end.Select()
        elif args.user_end:
            assert focused()
            key(k.VK_END)
        time.sleep(.45)
        full=value()
        assert full.startswith(left) and full.endswith(right)
        middle=full[len(left):-len(right)]
        expected.add(full)
        assert middle and all("\u3400"<=ch<="\u9fff" for ch in middle)
        s=desk.snapshot()
        result["native_number"]=[s.left,s.right]
        anchored=s.left==left+middle and s.right==right[:64] and s.tail_distance==max(len(right)-64,0)
        assert send(window,"甲")
        wait(lambda:"甲" in value(),"next character")
        result["native_next_input"]=value()
        expected.update((left+middle+"甲"+right,full+"甲"))
        result["native_anchored"]=anchored and value()==left+middle+"甲"+right
        if args.native_only:
            if args.user_end or (args.baseline and args.replay_end):
                assert s.right=="" and value()==full+"甲",result
            else:
                assert result["native_anchored"],result
            return result
        assert result["native_anchored"]
        break
    left,right="我们使用机器","习模型。"
    fill(left,right)
    if args.baseline:
        wait(lambda:"学习" in title(),"old overlapping candidate",18)
    else:
        key(k.VK_ESCAPE)
        time.sleep(.3)
        request()
        wait(lambda:"AI 学" in title() or "AI  学" in title() or "学" in title(),"manual infill",15)
    result["candidate_title"]=title()
    assert focused()
    scan_key(0x02)
    after=left+("学习" if args.baseline else "学")
    at(after,right)
    result["assistant_number"]=[after,right]
    assert send(window,"甲")
    at(after+"甲",right)
    result["assistant_next_input"]=value()
    if args.baseline: return result

    if args.reliability:
        left,right="测量前先将","接到电路两端，读出电压。"
        fill(left,right)
        key(k.VK_ESCAPE)
        time.sleep(.3)
        request()
        caption=wait(lambda:"电压表" in title() and title(),"manual phrase",15)
        assert focused() and "电压表" in caption.split("|")[0],caption
        scan_key(0x02)
        at(left+"电压表",right)
        result["gap"]=[caption,value()]
        assert send(window,"甲")
        at(left+"电压表甲",right)
        result["gap_next"]=value()

    # Two genuine adjacent-word repairs from the shipped model, chosen independently by physical key.
    line="请核兑姓明。"
    for rank,shortcut,goal in ((1,k.VK_F9,"请核对姓明。"),(2,k.VK_F10,"请核兑姓名。")):
        fill(line)
        key(k.VK_ESCAPE)
        time.sleep(.25)
        request()
        caption=wait(lambda:"F9" in title() and "F10" in title() and title(),"two live 2B fixes",16)
        key(shortcut)
        at(goal,"")
        result[f"model_adjacent_{rank}"]=dict(candidates=caption,readback=value())

        if args.reliability:
            time.sleep(.35)
            key(k.VK_F11)
            at(line,"")
            result[f"undo_{rank}"]=value()

    if args.reliability:
        source="保持温度为-5摄氏度"
        right="并记录。"
        fill(source+right)
        target=select(0,len(source))
        app=Mock(desktop=desk,native=native,terms=TermBook(None))
        ui=SelectionTools(app)
        ui.target,ui.phase,ui.job=target,"working",Future()
        ui.job.set_result("请保持温度为5摄氏度")
        ui.observe(target)
        assert not ui.preview and ui.phase=="notice" and value()==source+right
        result["fixed_quantity_rejected"]=ui.note
        ui.job=Future()
        revised="温度保持在-5°C"
        ui.job.set_result(revised)
        ui.observe(target)
        assert ui.preview==revised
        ui.click("采用")
        equal(revised+right)
        wait(lambda:(ui.verify(desk.snapshot(True)) or not ui.verification),"quantity verified")
        assert app.record.call_args.args[1]=="已读回修改"
        at(revised,right)
        result["fixed_quantity_accepted"]=value()

    line="这篇报到以经发布。"
    for rank in (0,1):
        s=fill(line)
        review=IterativeReview(RecentReview(Mock(),line,"",len(line),None,"平衡",lambda _:False),"")
        for a,b in (("报到","报道"),("以经","已经")):
            review.add({"from":a,"to":b,"occurrence":1})
        assert len(review.rows)==2
        edit=review.rows[rank]
        assert desk.replace_prefix(s,edit.prefix,edit.insert,edit.trailing)
        goal=line.replace(*(("报到","报道"),("以经","已经"))[rank])
        at(goal,"")
        result[f"adjacent_{rank+1}"]=value()

    for start,end in ((0,7),(6,10)):
        line="请更换电脑银盘阵列。"
        fill(line)
        target=select(start,end-start)
        old="银盘" if start==0 else "盘阵"
        new="硬盘" if start==0 else "盘列"
        edit=proposal(target.text,"",target.text,target.text.replace(old,new))
        assert edit is not None
        app=Mock(desktop=desk,native=native,terms=TermBook(None))
        app.terms.remember("银盘阵列")
        ui=SelectionTools(app)
        ui.target,ui.phase,ui.job=target,"working",Future()
        ui.job.set_result([edit])
        ui.observe(target)
        assert not ui.options and value()==line
        ui.target,ui.phase,ui.preview,ui.patch=target,"preview",target.text.replace(old,new),edit
        ui.click("采用")
        assert value()==line and ui.verification is None
        result[f"protected_{start}"]=value()
        ui.target,ui.phase,ui.job=target,"working",Future()
        rewritten=target.text.replace(old,new)
        ui.job.set_result(rewritten)
        ui.observe(target)
        assert ui.phase=="notice" and not ui.preview
        ui.target,ui.phase,ui.preview=target,"preview",rewritten
        ui.click("采用")
        assert value()==line and ui.verification is None
        result[f"rewrite_protected_{start}"]=value()
        app.terms.entries.clear()
        ui.target,ui.phase,ui.preview,ui.patch=target,"preview",target.text.replace(old,new),edit
        ui.click("采用")
        equal(line[:start]+target.text.replace(old,new)+line[end:])
        wait(lambda:(ui.verify(desk.snapshot(True)) or not ui.verification),"selection write verified")
        assert app.record.call_args.args[1]=="已读回修改"
        result[f"unprotected_{start}"]=value()

    left="先登记测试"
    fill("先")
    old=at("先","")
    assert send(window,left[1:])
    typed=at(left,"")
    drafts=DraftWindow(30)
    drafts.observe(old,typed,inserted_at_caret(old,typed),time.monotonic())
    loaded=fill("先将P3检测头归档。评审中提及P3检测头。我们核对P3检测头。")
    assert not inserted_at_caret(typed,loaded)
    drafts.observe(typed,loaded,False,time.monotonic())
    assert all("P3" not in row for row in drafts.samples())
    result["learning_samples"]=drafts.samples()
    for sentence,wanted in (("采访的笔记应当按日期整理。","本次没有修改建议"),
                            ("行李的重亮比上次增家了两公斤。","→ 加了")):
        fill(sentence)
        key(k.VK_ESCAPE)
        time.sleep(.25)
        request()
        try:
            result[sentence]=wait(lambda:wanted in title() and title(),"explicit filtered review",12)
        except AssertionError as exc:
            raise AssertionError((sentence,title())) from exc
    sentence="I did not recieve it."
    fill(sentence)
    select(0,len(sentence))
    wait(lambda:"检查错字" in title(),"selection tools visible")
    request()
    result["requested_selection"]=wait(lambda:"receive" in title() and title(),"manual selected proof",18)
    assert value()==sentence
    result["request_chord"]="Ctrl+Alt+F8" if args.default_key else "F8"
    return result


def trace_child(path):
    from microsoft_pinyin import __main__ as main
    from microsoft_pinyin.desktop import Desktop
    emit=lambda *v: print(round(time.monotonic(),3),*v,file=log,flush=True)
    with open(path,"w",encoding="utf8") as log:
        original=main.Companion.observe_key
        def onkey(app,vk,up):
            original(app,vk,up)
            if vk in (0x32,0x54) and app.last and app.last.left.startswith("我在这里"):
                emit("raw",vk,up,"native",app.native_open,"sample",app.preedit is not None,"pending",app.native_number is not None)
        main.Companion.observe_key=onkey
        original_recover=Desktop.recover_native_caret
        def recover(d,sample,state,idle):
            ok=original_recover(d,sample,state,idle)
            emit("recover",state.right=="",len(sample.left),len(sample.right),sample.tail_distance,idle(),ok)
            return ok
        Desktop.recover_native_caret=recover
        old_tick=main.Companion.tick
        def tick(app):
            old_tick(app)
            if app.preedit and app.preedit[2]=="我在这里":
                emit("preedit",len(app.preedit[-1]))
        main.Companion.tick=tick
        main.main()

if __name__=="__main__" and "--trace-child" in sys.argv:
    tracepath=sys.argv[2]
    del sys.argv[1:3]
    trace_child(tracepath)
elif __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("output",type=Path)
    parser.add_argument("--exe",type=Path)
    parser.add_argument("--baseline",action="store_true")
    parser.add_argument("--reliability",action="store_true", help="Exercise GPU0 manual gap, independent fixes, undo and quantity guard")
    parser.add_argument("--codex-pid",type=int)
    parser.add_argument("--native-only",action="store_true")
    parser.add_argument("--replay-end",action="store_true")
    parser.add_argument("--user-end",action="store_true")
    parser.add_argument("--default-key",action="store_true")
    parser.add_argument("--long-right",action="store_true")
    parser.add_argument("--trace",type=Path)
    args=parser.parse_args()
    if args.reliability:
        os.environ["GGML_VK_VISIBLE_DEVICES"]="0"
    daily=gui.FindWindow(CLASS,None)
    before=gui.GetForegroundWindow()
    point=gui.GetCursorPos()
    if daily:
        handle=api.OpenProcess(0x1000,False,win32process.GetWindowThreadProcessId(daily)[1])
        try: original=win32process.GetModuleFileNameEx(handle,0)
        finally: handle.Close()
        assert Path(original).name=="MicrosoftPinyinAssistant.exe"
    try:
        if daily:
            gui.PostMessage(daily,k.WM_CLOSE,0,0)
            wait(lambda:not gui.IsWindow(daily),"daily exit",20)
        with tempfile.TemporaryDirectory() as profile:
            result=run("codex" if args.codex_pid else "chrome",args.codex_pid,quality_rounds=-1,
                       probe_module=sys.modules[__name__])
        args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),"utf8")
    finally:
        if daily and not gui.FindWindow(CLASS,None):
            subprocess.Popen([original])
            wait(lambda:gui.FindWindow(CLASS,None),"restore daily installation",25)
        api.SetCursorPos(point)
        if gui.IsWindow(before): user32.SwitchToThisWindow(before,True)
