"""Exercise the packaged popup in the project's disposable RichEdit host."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

import win32api as api
import win32con as k
import win32gui as gui
import win32process
from desktop_smoke import ROOT, CLASS, Desktop, wait, user32
from microsoft_pinyin.preferences import load


def main():
    p=argparse.ArgumentParser()
    p.add_argument("exe",type=Path)
    p.add_argument("output",type=Path)
    args=p.parse_args()
    cfg=load()
    before=gui.GetForegroundWindow()
    point=gui.GetCursorPos()
    host=subprocess.Popen([str(ROOT/".cache/host/PinyinEditHost.exe"),"--microsoft-pinyin"])
    win=helper=popup=None
    try:
        win=wait(lambda:gui.FindWindow("PersonalSemanticTestHost","Microsoft Pinyin companion test"),"test host")
        assert win32process.GetWindowThreadProcessId(win)[1]==host.pid
        user32.SwitchToThisWindow(win,True)
        wait(lambda:gui.GetForegroundWindow()==win,"host foreground")
        gui.SendMessage(win,k.WM_COMMAND,101,0)
        edit=gui.FindWindowEx(win,0,"RICHEDIT50W",None)
        read=Desktop(host.pid).snapshot
        wait(read,"editor caret")
        with tempfile.TemporaryDirectory() as tmp:
            pref=Path(tmp)/"PersonalIME/microsoft-pinyin-companion.json"
            pref.parent.mkdir()
            pref.write_text(json.dumps(dict(model=cfg["model"],device=cfg["device"],enabled=True,
                proof_delay_ms=0,delay_ms=40,other_correct_keys=["F9","F10"])), "utf8")
            helper=subprocess.Popen([str(args.exe.resolve()),"--test-pid",str(host.pid)],env=dict(os.environ,LOCALAPPDATA=tmp))
            try:
                popup=wait(lambda:gui.FindWindow(CLASS+str(host.pid),None),"isolated packaged tray",40)
                # A first short edit checks startup readiness.
                time.sleep(2)
                def set_text(text):
                    assert gui.GetForegroundWindow()==win
                    gui.SendMessage(edit,k.WM_SETTEXT,0,"")
                    time.sleep(.35)
                    gui.SendMessage(edit,0xc2,1,text)
                    wait(lambda:(s:=read()) and s.left==text,"host text")
                def title():
                    return gui.GetWindowText(popup) if gui.IsWindowVisible(popup) else ""
                line="Our ofice will reopne in Febuary."
                set_text(line)
                seen=[]
                def three():
                    label=title()
                    if "→" in label and (not seen or label!=seen[-1]): seen.append(label)
                    return label if all(w in label for w in ("→ office","→ reopen","→ February")) else ""
                last=wait(three,"three independently selectable edits",25)
                assert last.index("→ office")<last.index("→ reopen")<last.index("→ February")
                gui.PostMessage(popup,k.WM_HOTKEY,33,0)
                written=wait(lambda:(s:=read()) and s.left=="Our ofice will reopne in February." and s.left,
                             "third edit only")
                left,right="请把桌上的","插进锁孔再转半圈。"
                set_text(left+right)
                time.sleep(2)
                gui.SendMessage(edit,0xb1,len(left)+1,len(left)+1)
                wait(lambda:(s:=read()) and s.left==left+right[:1],"nearby caret")
                assert gui.GetForegroundWindow()==win
                api.keybd_event(k.VK_LEFT,0,0,0)
                api.keybd_event(k.VK_LEFT,0,k.KEYEVENTF_KEYUP,0)
                dest=wait(lambda:(s:=read()) and s.left==left and s.right==right and s,"arrow at gap")
                arrow=wait(lambda:"钥匙" in (t:=title()) and "纠错" not in t and t,"arrow infill",12)
                x,y,w,h=dest.rect
                gui.SendMessage(edit,0xb1,-1,-1)
                wait(lambda:(s:=read()) and s.left==left+right,"end")
                wait(lambda:not title(),"previous suggestions cleared")
                pos=(x+1,y+max(1,h//2))
                assert gui.WindowFromPoint(pos)==edit
                api.SetCursorPos(pos)
                api.mouse_event(k.MOUSEEVENTF_LEFTDOWN,0,0,0,0)
                api.mouse_event(k.MOUSEEVENTF_LEFTUP,0,0,0,0)
                wait(lambda:(s:=read()) and s.left==left and s.right==right,"click at gap")
                click=wait(lambda:"钥匙" in (t:=title()) and "纠错" not in t and t,"mouse infill",12)
                args.output.write_text(json.dumps(dict(progress=seen,third_only=written,arrow=arrow,click=click),
                                                  ensure_ascii=False,indent=2),"utf8")
            finally:
                if popup: gui.PostMessage(popup,k.WM_CLOSE,0,0)
                if helper: helper.wait(25)
    finally:
        if win: gui.PostMessage(win,k.WM_CLOSE,0,0)
        host.wait(10)
        api.SetCursorPos(point)
        if before and gui.IsWindow(before): user32.SwitchToThisWindow(before,True)


if __name__=="__main__":
    main()
