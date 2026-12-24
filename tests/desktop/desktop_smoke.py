"""Interactive smoke test. All synthetic input targets the dedicated test process."""
from keyboard_state import lowercase_keyboard, scan_key
from pathlib import Path
import json
import subprocess
import sys
import time

import win32api as api
import win32con as k
import win32gui as gui
import win32process

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from microsoft_pinyin.desktop import Desktop, user32
from microsoft_pinyin.__main__ import CLASS
from tray_switch_checks import candidate_menu_item
import ctypes

user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))


def wait(check, name, seconds=6):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        time.sleep(.06)
    raise AssertionError("Timeout: " + name)


@lowercase_keyboard()
def run():
    host = subprocess.Popen([str(ROOT / ".cache/host/PinyinEditHost.exe"), "--microsoft-pinyin"])
    helper = None
    report = {}
    try:
        window = wait(lambda: gui.FindWindow("PersonalSemanticTestHost", "Microsoft Pinyin companion test"), "host")
        assert win32process.GetWindowThreadProcessId(window)[1] == host.pid
        if gui.GetForegroundWindow() != window:
            api.keybd_event(k.VK_MENU, 0, 0, 0)
            api.keybd_event(k.VK_MENU, 0, k.KEYEVENTF_KEYUP, 0)
            try:
                gui.SetForegroundWindow(window)
            except Exception:
                user32.SwitchToThisWindow(window, True)
            wait(lambda: gui.GetForegroundWindow()==window, "test host foreground")
        gui.SendMessage(window, k.WM_COMMAND, 101, 0)
        desktop = Desktop(host.pid)
        read = desktop.snapshot
        wait(read, "focused editable RichEdit")
        edit = gui.FindWindowEx(window, 0, "RICHEDIT50W", None)

        def key(v):
            assert gui.GetForegroundWindow() == window and read()
            api.keybd_event(v, 0, 0, 0)
            api.keybd_event(v, 0, k.KEYEVENTF_KEYUP, 0)
            time.sleep(.06)

        def type_keys(word):
            for c in word.upper():
                key(ord(c))

        def exact(text):
            return wait(lambda: (s := read()) and not s.composing and s.left == text, "committed " + text)

        def seed(text):
            if text:
                gui.SendMessage(edit, k.WM_SETTEXT, 0, "")
                time.sleep(.22)
            gui.SendMessage(edit, k.WM_SETTEXT, 0, text)
            gui.SendMessage(edit, 0xB1, -1, -1)
            exact(text)

        native = {}
        for code, expected in (("pyt","PyTorch"),("github","GitHub"),("opencv","OpenCV"),("yolo","YOLO")):
            type_keys(code)
            if not read().composing and read().left.lower()==code:
                seed("")
                key(k.VK_SHIFT)
                time.sleep(.25)
                type_keys(code)
            assert read().composing, read()
            key(ord("2"))
            exact(expected)
            native[code] = expected
            seed("")
        report["native_slot_2_companion_off"] = native
        helper = subprocess.Popen([sys.executable, "-m", "microsoft_pinyin", "--test-pid", str(host.pid)], cwd=ROOT)
        def helper_window():
            found = []
            gui.EnumWindows(lambda h, _: found.append(h) if gui.GetClassName(h) == CLASS + str(host.pid) else None, None)
            return found[0] if found else None
        strip = wait(helper_window, "assistant startup")
        def label(marker):
            return wait(lambda: gui.IsWindowVisible(strip) and marker in (s := gui.GetWindowText(strip)) and s,
                        "visible " + marker)
        def click():
            rect = gui.GetWindowRect(strip)
            x, y = rect[0]+20, rect[1]+14
            assert gui.WindowFromPoint((x,y)) == strip
            pos = gui.GetCursorPos()
            try:
                api.SetCursorPos((x,y))
                api.mouse_event(k.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
                api.mouse_event(k.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
            finally:
                api.SetCursorPos(pos)
        type_keys("nihao")
        report["composition"] = read().composing
        key(k.VK_SPACE)
        exact("你好")
        type_keys("pyto")
        original_preedit=read().composing
        assert original_preedit
        time.sleep(1)
        assert not gui.IsWindowVisible(strip) and read().composing==original_preedit
        key(k.VK_RETURN)
        exact("你好pyto")
        label("PyTorch")
        assert gui.GetForegroundWindow()==window
        scan_key(0x02)
        report["native_preedit_suppressed"]=True
        exact("你好PyTorch")
        type_keys("ceshi")
        key(k.VK_SPACE)
        exact("你好PyTorch测试")
        report["mixed_no_shift"] = "你好PyTorch测试"
        seed("这份实验报告还需要")
        chinese = label("AI").split()[1]
        scan_key(0x02)
        exact("这份实验报告还需要" + chinese)
        report["local_model_zh"] = chinese
        seed("Good morning, how are ")
        english = label("AI").split()[1]
        api.keybd_event(k.VK_CONTROL,0,0,0)
        time.sleep(.04)
        key(ord("1"))
        api.keybd_event(k.VK_CONTROL,0,k.KEYEVENTF_KEYUP,0)
        exact("Good morning, how are " + english)
        report["local_model_en_hotkey"] = "Good morning, how are " + english
        seed("这份实验报告还需要")
        label("AI")
        gui.SendMessage(edit, 0xB1, 0, 1)
        wait(lambda: not gui.IsWindowVisible(strip), "selection clears old candidate")
        assert not read()
        gui.SendMessage(edit, 0xB1, -1, -1)
        assert candidate_menu_item(strip,k.WM_RBUTTONUP,select=True)
        assert not candidate_menu_item(strip,k.WM_RBUTTONUP)
        seed("")
        type_keys("pyt")
        time.sleep(.7)
        assert not gui.IsWindowVisible(strip)
        key(ord("2"))
        exact("PyTorch")
        report["disabled_still_native"] = True
        print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
        return report
    finally:
        if helper:
            if 'strip' in locals() and gui.IsWindow(strip):
                gui.PostMessage(strip, k.WM_CLOSE, 0, 0)
            try:
                helper.wait(3)
            except subprocess.TimeoutExpired:
                helper.terminate()
        if host.poll() is None:
            host.terminate()
        host.wait()


if __name__ == "__main__":
    run()

