"""Check the candidate switch in a real Windows menu using temporary preferences."""
import argparse
import ctypes
from ctypes import wintypes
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

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from microsoft_pinyin import preferences
from microsoft_pinyin.__main__ import CLASS, TRAY, Companion
from microsoft_pinyin.desktop import user32


def wait_for(check, label):
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(.025)
    raise AssertionError(label)


def candidate_menu_item(tray, button, select=False):
    """Read the exact item's checked flag, optionally selecting it on a test tray."""
    pid = win32process.GetWindowThreadProcessId(tray)[1]
    if select:
        assert gui.GetClassName(tray).startswith(CLASS) and gui.GetClassName(tray)!=CLASS
    user32.AllowSetForegroundWindow(pid)
    gui.PostMessage(tray,TRAY,1,button)

    def item():
        windows = []
        def visit(hwnd,_):
            if (gui.GetClassName(hwnd)=="#32768" and gui.IsWindowVisible(hwnd)
                    and win32process.GetWindowThreadProcessId(hwnd)[1]==pid):
                windows.append(hwnd)
        gui.EnumWindows(visit,None)
        for hwnd in windows:
            # MN_GETHMENU gives the handle of this native popup menu.
            _,menu = gui.SendMessageTimeout(hwnd,0x01e1,0,0,k.SMTO_ABORTIFHUNG,200)
            label = ctypes.create_unicode_buffer(64)
            if user32.GetMenuStringW(ctypes.c_void_p(menu),0,label,len(label),k.MF_BYPOSITION) and label.value=="显示辅助候选":
                flags=gui.GetMenuState(menu,0,k.MF_BYPOSITION)
                return hwnd,menu,bool(flags & k.MF_CHECKED)

    try:
        popup,menu,checked = wait_for(item,"candidate checkbox did not appear")
        if select:
            rect = wintypes.RECT()
            assert user32.GetMenuItemRect(None,ctypes.c_void_p(menu),0,ctypes.byref(rect))
            point = ((rect.left+rect.right)//2,(rect.top+rect.bottom)//2)
            assert gui.WindowFromPoint(point)==popup
            previous=gui.GetCursorPos()
            try:
                api.SetCursorPos(point)
                assert gui.WindowFromPoint(gui.GetCursorPos())==popup
                api.mouse_event(k.MOUSEEVENTF_LEFTDOWN,0,0,0,0)
                time.sleep(.05)
                api.mouse_event(k.MOUSEEVENTF_LEFTUP,0,0,0,0)
            finally:
                api.SetCursorPos(previous)
        else:
            gui.PostMessage(tray,k.WM_CANCELMODE,0,0)
        wait_for(lambda:not gui.IsWindow(popup) or not gui.IsWindowVisible(popup),"menu did not close")
        return checked
    finally:
        gui.PostMessage(tray,k.WM_CANCELMODE,0,0)


def fixture(path,owner):
    preferences.PREFS = path
    class TrayFixture(Companion):
        def configure(self,requested):
            pass  # The switch and menus do not require inference.
    app = TrayFixture(owner)
    app.persist = True
    app.run()


def run():
    report = {}
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)/"settings.json"
        initial = preferences.defaults()
        preferences.save(initial,path)
        def saved():
            return json.loads(path.read_text("utf8"))
        # Exercise both directions and relaunch once more to read the final saved state.
        owner=os.getpid()
        for action,enabled in (("disable",True),("restore",False),("final_restart_enabled",True)):
            proc=subprocess.Popen([sys.executable,"-B",str(Path(__file__).resolve()),"--fixture",str(path),"--owner",str(owner)],cwd=ROOT)
            tray = None
            try:
                tray=wait_for(lambda:gui.FindWindow(CLASS+str(owner),None),"isolated tray failed to start")
                menu_states=[candidate_menu_item(tray,button) for button in (k.WM_LBUTTONUP,k.WM_RBUTTONUP)]
                assert menu_states==[enabled,enabled] and saved()==dict(initial,enabled=enabled)
                if action=="final_restart_enabled":
                    report[action]=enabled
                    continue
                assert candidate_menu_item(tray,k.WM_LBUTTONUP,select=True)==enabled
                wait_for(lambda:saved()==dict(initial,enabled=not enabled),"only the enabled flag should change")
                report[action]=dict(menu_checked=menu_states,saved_enabled=not enabled)
            finally:
                if tray: gui.PostMessage(tray,k.WM_CLOSE,0,0)
                try: proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    proc.wait(timeout=5)
    return report


if __name__=="__main__":
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture",type=Path,help=argparse.SUPPRESS)
    parser.add_argument("--owner",type=int,help=argparse.SUPPRESS)
    args=parser.parse_args()
    if args.fixture: fixture(args.fixture,args.owner)
    else: print(json.dumps(run(),ensure_ascii=False))
