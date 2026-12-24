"""Drive the actual tray, symbol keys and mouse buttons in an isolated Chrome textarea."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import win32api as api
import win32con as k
import win32gui as gui
import win32process
from apps_smoke import run
from desktop_smoke import ROOT,CLASS,wait
from microsoft_pinyin.desktop import uia,user32,SelectedText
from microsoft_pinyin.preferences import load
from microsoft_pinyin.mouse_shortcuts import MouseShortcuts, MOUSE_ACTION


def launch(pid,mode):
    pref=Path(profile)/"PersonalIME/microsoft-pinyin-companion.json"
    pref.parent.mkdir()
    cfg=load()
    cfg.update(enabled=True,learn_terms=False,keys=["Num+"]+[f"Ctrl+{i}" for i in range(2,10)],
               request_key="Ctrl++",correct_key="-",other_correct_keys=[".","侧键2"],undo_key="Mouse4",
               dismiss="中键",selection_strategy="逐轮纠错",iterative_proof=True,iterative_prompt="",
               delay_ms=5000,proof_delay_ms=5000,proofread=True,spelling_filter=False,caret_prediction=False,
               no_prediction_apps=[],no_proof_apps=[],prediction_auto_hide=False,proof_auto_hide=False)
    pref.write_text(json.dumps(cfg),"utf8")
    command=[str(args.exe.resolve())] if args.exe else [sys.executable,"-m","microsoft_pinyin"]
    return subprocess.Popen(command+["--test-pid",str(pid)],cwd=ROOT,env=dict(os.environ,LOCALAPPDATA=profile)),None


def probe_app(mode,window,popup,field,desk,focused,value,equal,clear,key,expected,initial,trace):
    import psutil
    from urllib.request import urlopen
    tray=psutil.Process(win32process.GetWindowThreadProcessId(popup)[1])
    def ready():
        for child in tray.children():
            if child.name().lower()=="llama-server.exe":
                arguments=child.cmdline()
                try:
                    with urlopen("http://127.0.0.1:"+arguments[arguments.index("--port")+1]+"/health",timeout=.5) as response:
                        return json.load(response).get("status")=="ok"
                except OSError: pass
        return False
    wait(ready,"isolated model ready",30)
    time.sleep(.6)
    line="Our ofice will reopne in Febuary."
    setter=field.GetCurrentPattern(uia.UIA_ValuePatternId).QueryInterface(uia.IUIAutomationValuePattern)
    text=field.GetCurrentPattern(uia.UIA_TextPatternId).QueryInterface(uia.IUIAutomationTextPattern)
    result={}
    def title():
        return gui.GetWindowText(popup) if gui.IsWindowVisible(popup) else ""
    def fill(s):
        assert focused()
        setter.SetValue(s)
        expected.add(s)
        key(k.VK_END)
        wait(lambda:(c:=desk.snapshot()) and c.left==s,"source text and caret")
        time.sleep(.25)
    def chord(vk,mods=()):
        assert focused()
        for mod in mods: api.keybd_event(mod,0,0,0)
        time.sleep(.07)
        api.keybd_event(vk,0,0,0)
        time.sleep(.08)
        api.keybd_event(vk,0,k.KEYEVENTF_KEYUP,0)
        for mod in reversed(mods): api.keybd_event(mod,0,k.KEYEVENTF_KEYUP,0)
    def request():
        chord(0xbb,(k.VK_CONTROL,k.VK_SHIFT))
    def mouse(vk):
        box=field.CurrentBoundingRectangle
        point=(box.left+15,box.top+9)
        assert focused() and gui.GetAncestor(gui.WindowFromPoint(point),2)==window
        api.SetCursorPos(point)
        down,up,data=(0x20,0x40,0) if vk==4 else (0x80,0x100,vk-4)
        api.mouse_event(down,0,0,data,0)
        time.sleep(.09)
        api.mouse_event(up,0,0,data,0)
    def three():
        s=title()
        return s if all("→ "+w in s for w in ("office","reopen","February")) else None
    prefix,suffix="选区之前。","选区之后。"
    fill(prefix+line+suffix)
    selection=text.DocumentRange.Clone()
    selection.MoveEndpointByRange(1,selection,0)
    selection.Move(0,len(prefix))
    selection.MoveEndpointByUnit(1,0,len(line))
    selection.Select()
    wait(lambda:isinstance((s:=desk.snapshot(True)),SelectedText) and s.text==line,"exact selection")
    wait(lambda:"检查错字" in title(),"selection menu")
    request()
    seen=[]
    def record():
        s=title()
        if s and "采用" in s and (not seen or s!=seen[-1]): seen.append(s)
        return three()
    try: wait(record,"three selected suggestions",12)
    except AssertionError as exc: raise AssertionError((title(),seen,value()==prefix+line+suffix)) from exc
    assert value()==prefix+line+suffix
    # First preview action in the real owner-drawn popup, below its two lines.
    dpi=user32.GetDpiForWindow(popup)
    point=gui.ClientToScreen(popup,(round(24*dpi/96),round(78*dpi/96)))
    assert gui.WindowFromPoint(point)==popup
    api.SetCursorPos(point)
    api.mouse_event(k.MOUSEEVENTF_LEFTDOWN,0,0,0,0)
    api.mouse_event(k.MOUSEEVENTF_LEFTUP,0,0,0,0)
    equal(prefix+line.replace("ofice","office")+suffix)
    result["selected"]=dict(progress=seen,readback=value())
    time.sleep(.9)
    for index,(before,after) in enumerate((("ofice","office"),("reopne","reopen"),("Febuary","February"))):
        fill(line)
        request()
        wait(three,"automatic suggestions recalled by Ctrl++",15)
        if index==2: mouse(6)
        else: chord((0xbd,0xbe)[index])
        goal=line.replace(before,after)
        equal(goal)
        result[("-",".","Mouse5")[index]]=value()
        time.sleep(.3)
        mouse(5)
        equal(line)
        result["undo"+str(index)]=value()
        time.sleep(.75)
    fill("pyto")
    request()
    wait(lambda:"PyTorch" in title(),"literal English completion",12)
    mouse(4)
    wait(lambda:not title(),"middle button dismissed")
    assert value()=="pyto"
    request()
    previous=wait(lambda:"PyTorch" in title() and title(),"completion again",12)
    chord(0x6b)
    try: equal("PyTorch")
    except AssertionError as exc: raise AssertionError((previous,title(),value(),result)) from exc
    result["Num+"]=value()
    result["middle_dismiss"]=True
    return result


def passthrough():
    events=[]
    def proc(hwnd,msg,w,l):
        if msg==MOUSE_ACTION or msg in (0x207,0x208,0x20b,0x20c):
            events.append((hwnd,msg))
            return 0
        return gui.DefWindowProc(hwnd,msg,w,l)
    wc=gui.WNDCLASS()
    wc.lpszClassName=f"ShortcutButtonProbe{os.getpid()}"
    wc.hInstance=api.GetModuleHandle(None)
    wc.lpfnWndProc=proc
    gui.RegisterClass(wc)
    windows=[]
    listener=None
    try:
        for x in (60,320):
            windows.append(gui.CreateWindow(wc.lpszClassName,"快捷键测试",k.WS_OVERLAPPEDWINDOW|k.WS_VISIBLE,
                                            x,80,240,150,0,0,wc.hInstance,None))
        owner,other=windows
        listener=MouseShortcuts(owner)
        listener.bind(123,2,5,owner)
        def test(window,ctrl,want_action):
            gui.PumpWaitingMessages()
            gui.SetWindowPos(window,k.HWND_TOPMOST,0,0,0,0,k.SWP_NOMOVE|k.SWP_NOSIZE|k.SWP_NOACTIVATE)
            point=gui.ClientToScreen(window,(30,30))
            assert gui.WindowFromPoint(point)==window
            api.SetCursorPos(point)
            api.mouse_event(k.MOUSEEVENTF_LEFTDOWN,0,0,0,0)
            api.mouse_event(k.MOUSEEVENTF_LEFTUP,0,0,0,0)
            wait(lambda:(gui.PumpWaitingMessages() or gui.GetForegroundWindow()==window),"button probe foreground")
            events.clear()
            if ctrl: api.keybd_event(k.VK_CONTROL,0,0,0)
            try:
                api.mouse_event(0x80,0,0,1,0)
                time.sleep(.05)
                api.mouse_event(0x100,0,0,1,0)
            finally:
                if ctrl: api.keybd_event(k.VK_CONTROL,0,k.KEYEVENTF_KEYUP,0)
            deadline=time.monotonic()+1.5
            while time.monotonic()<deadline and len(events)<(1 if want_action else 2):
                gui.PumpWaitingMessages()
                time.sleep(.015)
            assert events==([(owner,MOUSE_ACTION)] if want_action else [(window,0x20b),(window,0x20c)]),events
        test(owner,False,False)
        test(owner,True,True)
        test(other,True,False)
        listener.unbind(123)
        test(owner,True,False)
        return dict(unmatched_modifier=True,configured_chord=True,other_window=True,removed_binding=True)
    finally:
        if listener:listener.close()
        for window in windows:
            if gui.IsWindow(window):gui.DestroyWindow(window)
        gui.UnregisterClass(wc.lpszClassName,wc.hInstance)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("output",type=Path)
    parser.add_argument("--exe",type=Path)
    args=parser.parse_args()
    daily=gui.FindWindow(CLASS,None)
    foreground=gui.GetForegroundWindow()
    pointer=gui.GetCursorPos()
    if daily:
        handle=api.OpenProcess(0x1000,False,win32process.GetWindowThreadProcessId(daily)[1])
        try: original=win32process.GetModuleFileNameEx(handle,0)
        finally:handle.Close()
        assert Path(original).name=="MicrosoftPinyinAssistant.exe"
    try:
        if daily:
            gui.PostMessage(daily,k.WM_CLOSE,0,0)
            wait(lambda:not gui.IsWindow(daily),"daily tray exit",20)
        with tempfile.TemporaryDirectory() as profile:
            out=run("chrome",None,quality_rounds=-1,probe_module=sys.modules[__name__])
        args.output.write_text(json.dumps(out,ensure_ascii=False,indent=2),"utf8")
        out["mouse_passthrough"]=passthrough()
        args.output.write_text(json.dumps(out,ensure_ascii=False,indent=2),"utf8")
    finally:
        if daily and not gui.FindWindow(CLASS,None):
            subprocess.Popen([original,"--login"])
            wait(lambda:gui.FindWindow(CLASS,None),"daily tray restored",25)
        api.SetCursorPos(pointer)
        if gui.IsWindow(foreground):user32.SwitchToThisWindow(foreground,True)
