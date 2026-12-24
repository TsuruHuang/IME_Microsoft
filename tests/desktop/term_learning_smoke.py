"""Synthetic learning checks. --native temporarily adds and removes one owned phrase."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time

import win32api as api
import win32con as k
import win32gui as gui
import win32process

from desktop_smoke import ROOT,wait,CLASS
from microsoft_pinyin.__main__ import Companion
from microsoft_pinyin.editing import note_input
from keyboard_state import lowercase_keyboard
from microsoft_pinyin.backend import Backend
from microsoft_pinyin.desktop import Desktop,Caret
from microsoft_pinyin.preferences import load
from microsoft_pinyin.proofread import Correction
from microsoft_pinyin.terms import DraftWindow,TermBook,extract,learn_batch
from microsoft_pinyin.term_window import preview,synchronize,undo
from microsoft_pinyin.native_terms import NativePhrases


def sample():
    drafts=DraftWindow(30)
    def caret(value): return Caret(1,(1,),(0,0,1,10),value,"","",False)
    old=caret("已有的历史邮件。")
    for text in ["先检查","先检查云母确陷","先检查云母","先检查云母缺陷样本。","先检查云母缺陷样本。今天要标注",
                 "先检查云母缺陷样本。今天要标注云母缺陷。","先检查云母缺陷样本。今天要标注云母缺陷。复核这批云母缺陷的边界"]:
        new=caret("已有的历史邮件。"+text)
        if old.left.startswith(new.left):
            drafts.backspace(old)
        drafts.observe(old,new,new.left.startswith(old.left),time.monotonic())
        old=new
    assert drafts.samples()==("先检查云母缺陷样本","今天要标注云母缺陷","复核这批云母缺陷的边界")
    return drafts.samples()


def window_checks():
    window=DraftWindow(3)
    base="原有文档"*80
    def end(text): return Caret(1,(2,),(0,0,1,12),text[-256:],"","",False)
    old=end(base);text=base
    for fragment in ("检查云","母缺陷。","校对云母缺陷。","账号 test@example.com。","复核云母缺陷。","对比云母缺陷。"):
        text+=fragment
        new=end(text)
        window.observe(old,new,True,1)
        old=new
    assert window.samples()==("校对云母缺陷","复核云母缺陷","对比云母缺陷")
    window.observe(old,None,False,2)
    assert not window.active and not window.before and not window.after
    assert len(window.samples())==3
    for sent in (True,False):
        draft=DraftWindow(30)
        draft.observe(end(""),end("刚输入的云母术语"),True,time.monotonic())
        if sent: draft.enter()
        draft.observe(end("刚输入的云母术语"),end(""),False,time.monotonic())
        assert bool(draft.samples())==sent


def scheduler_check():
    """Exercise the production scheduler with synthetic UIA snapshots, without global input."""
    app=Companion(os.getpid())
    base="这是打开前就存在的一段。"
    state=Caret(1,(1,),(0,0,1,10),base,"","",False)
    app.desktop.snapshot=lambda **kwargs:state
    app.native.find=lambda:None
    try:
        if not app.settings["enabled"]: app.toggle()
        def spin(check,name):
            def poll():
                gui.PumpWaitingMessages()
                app.tick()
                return check()
            return wait(poll,name,30)
        spin(lambda:app.backend,"local model ready")
        app.configure(dict(app.settings,keys=[""]*9,proofread=False))
        app.set_learning(True,30)
        app.tick()
        for suffix in ("先检查云母","先检查云母确陷","先检查云母","先检查云母缺陷样本。",
                       "先检查云母缺陷样本。今天要标注云母缺陷。",
                       "先检查云母缺陷样本。今天要标注云母缺陷。复核这批云母缺陷的边界"):
            # A bounded Ctrl+V signal only for actual synthetic appends. Two
            # backspaces delete the wrong suffix before the corrected insertion.
            if (base+suffix).startswith(state.left):
                app.input_signal=note_input(None,state,time.monotonic(),ord("V"),True,False,False)
            else:
                app.drafts.backspace(state)
            state=Caret(1,(1,),(0,0,1,10),base+suffix,"","",False)
            app.tick()
        assert app.drafts.samples()==sample()
        spin(lambda:"云母缺陷" in app.terms.entries,"idle extraction and admission")
        app.set_learning(False,30)
        assert not app.drafts.samples() and app.terms.completion("云母","")
        from microsoft_pinyin.term_window import TermWindow
        dialog=TermWindow(app)
        dialog.root.withdraw()
        try:
            dialog.word.set("试验术语");dialog.code.set("syt");dialog.save()
            dialog.refresh();dialog.grid.selection_set("试验术语");dialog.select()
            dialog.word.set("验证术语");dialog.save()
            assert "试验术语" not in app.terms.entries and app.terms.entries["验证术语"]["code"]=="syt"
            dialog.refresh();dialog.grid.selection_set("验证术语");dialog.block()
            assert app.terms.entries["验证术语"]["state"]=="blocked"
        finally:dialog.root.destroy()
        return True
    finally:
        app.running=False
        app.run()


@lowercase_keyboard()
def native_check(book):
    assert not gui.FindWindow(CLASS,None),"Pause by exiting the daily companion for this standalone acceptance check"
    native=NativePhrases()
    word="云母缺陷"
    key=(book.entries[word]["code"],2,word)
    assert preview(book,[word],native.scan())==[(key,"添加")],"Test slot already in use"
    host=None
    try:
        synchronize(book,native,key,"添加")
        assert book.entries[word]["state"]=="owned"
        assert preview(book,[word],native.scan())==[(key,"系统已有")]
        book.remember("云母样词")
        book.update("云母样词",code=key[0])
        assert preview(book,["云母样词"],native.scan())[0][1]=="冲突，跳过"
        host=subprocess.Popen([str(ROOT/".cache/host/PinyinEditHost.exe"),"--microsoft-pinyin"])
        window=wait(lambda:gui.FindWindow("PersonalSemanticTestHost","Microsoft Pinyin companion test"),"RichEdit")
        assert win32process.GetWindowThreadProcessId(window)[1]==host.pid
        api.keybd_event(k.VK_MENU,0,0,0);api.keybd_event(k.VK_MENU,0,k.KEYEVENTF_KEYUP,0)
        gui.SetForegroundWindow(window)
        gui.SendMessage(window,k.WM_COMMAND,101,0)
        edit=gui.FindWindowEx(window,0,"RICHEDIT50W",None)
        point=gui.ClientToScreen(edit,(18,18))
        assert gui.WindowFromPoint(point)==edit
        cursor=api.GetCursorPos()
        api.SetCursorPos(point)
        api.mouse_event(k.MOUSEEVENTF_LEFTDOWN,0,0);api.mouse_event(k.MOUSEEVENTF_LEFTUP,0,0)
        api.SetCursorPos(cursor)
        read=Desktop(host.pid).snapshot
        wait(read,"editor focused")
        def tap(vk):
            assert gui.GetForegroundWindow()==window
            api.keybd_event(vk,0,0,0);api.keybd_event(vk,0,k.KEYEVENTF_KEYUP,0)
            time.sleep(.08)
        tap(ord(key[0][0].upper()))
        first=wait(lambda:(s:=read()) and (s.left or s.composing) and s,"first typed syllable")
        if not first.composing and first.left.lower()==key[0][0]:
            tap(k.VK_BACK);tap(k.VK_SHIFT);tap(ord(key[0][0].upper()))
        for ch in key[0][1:]: tap(ord(ch.upper()))
        state=read()
        assert state.composing,(state.left,state.composing)
        print("native preedit:",state.composing,flush=True)
        tap(ord("2"))
        result=read()
        print("native selection:",result.left if result else None,flush=True)
        wait(lambda:(state:=read()) and not state.composing and state.left==word,"native slot 2")
    finally:
        if host: host.terminate();host.wait()
        if book.entries[word]["state"] in ("owned","removing"):
            undo(book,NativePhrases(),word)
        elif book.entries[word]["state"]=="adding":
            NativePhrases().remove(key)
        assert key not in NativePhrases().scan(),"Synthetic native entry remains"
    return {"code":key[0],"slot":2,"committed":word,"companion_running":False,"undone":True}


def run(native=False):
    samples=sample()
    window_checks()
    s=load();b=Backend(s["model"],s["device"]).start()
    try:
        result=extract(b,samples,set(),threading.Event())
        assert result=={"云母缺陷":3},result
        assert not extract(b,["今天开会了","今天下雨了","今天没空"],set(),threading.Event())
        blocked={"云母缺陷":{"count":3,"state":"blocked"}}
        assert "云母缺陷" not in learn_batch(b,samples+("请定位云母缺陷",),blocked,threading.Event())
    finally:b.close()
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/"terms.json"
        book=TermBook(path)
        book.remember("云母缺陷",3)
        book=TermBook(path)
        assert book.completion("先标注云母","").insert=="云母缺陷"
        change=Correction("修正","确认","纠错",prefix="缺陷")
        assert book.protects("云母缺陷",change)
        assert not book.protects("另一处缺陷",change)
        assert all(line not in path.read_text("utf8") for line in samples)
        report={"model":b.model.name,"learnt":result,"edited_typo_excluded":True,"completion_and_protection":True}
        if native:report["native"]=native_check(book)
        book.update("云母缺陷",state="blocked")
        alternative=book.completion("云母","")
        assert not alternative or alternative.insert!="云母缺陷"
        assert TermBook(path).entries["云母缺陷"]["state"]=="blocked"
        return report


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--native",action="store_true")
    parser.add_argument("--scheduler",action="store_true")
    args=parser.parse_args()
    report=run(args.native)
    if args.scheduler: report["idle_scheduler"]=scheduler_check()
    print(json.dumps(report,ensure_ascii=False,indent=2))
