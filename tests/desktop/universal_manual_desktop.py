"""Exercise the running release in an isolated Microsoft Edge window using a local page."""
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

import win32api
import win32clipboard
import win32con as k
import win32gui as gui
import win32process

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from app_middle_writeback import installed
from microsoft_pinyin.__main__ import CLASS, TRAY
from microsoft_pinyin.desktop import Desktop, executable_name, send, send_keys, uia, user32
from microsoft_pinyin.preferences import load, parse_key

TEXT = "Our ofice will reopne in Febuary."
MARKER = "IME-OLD-MARKER-2026"
TITLE = "IME universal fallback verification"
TOOL = "微软拼音助手 · 手动工具"


def wait(fn, label):
    end = time.monotonic() + 6
    while time.monotonic() < end:
        if value := fn():
            return value
        time.sleep(.04)
    raise AssertionError(label)


def chord(window, *keys):
    assert send_keys(window, [(vk, 0, 0) for vk in keys])
    try:
        time.sleep(.08)
    finally:
        for vk in reversed(keys):
            win32api.keybd_event(vk, 0, k.KEYEVENTF_KEYUP, 0)


def tray_item(tray):
    pid = win32process.GetWindowThreadProcessId(tray)[1]
    user32.AllowSetForegroundWindow(pid)
    gui.PostMessage(tray, TRAY, 1, k.WM_RBUTTONUP)

    def locate():
        hwnd = gui.FindWindow("#32768", None)
        if not hwnd or win32process.GetWindowThreadProcessId(hwnd)[1] != pid:
            return None
        _, menu = gui.SendMessageTimeout(hwnd, 0x01e1, 0, 0, k.SMTO_ABORTIFHUNG, 200)
        for i in range(gui.GetMenuItemCount(menu)):
            label = ctypes.create_unicode_buffer(64)
            user32.GetMenuStringW(wintypes.HMENU(menu), i, label, len(label), k.MF_BYPOSITION)
            if label.value == "打开手动工具…":
                rect = wintypes.RECT()
                assert user32.GetMenuItemRect(None, wintypes.HMENU(menu), i, ctypes.byref(rect))
                return hwnd, ((rect.left+rect.right)//2, (rect.top+rect.bottom)//2)

    hwnd, point = wait(locate, "native tray menu item")
    assert gui.WindowFromPoint(point) == hwnd
    cursor = gui.GetCursorPos()
    try:
        win32api.SetCursorPos(point)
        win32api.mouse_event(k.MOUSEEVENTF_LEFTDOWN, 0, 0)
        win32api.mouse_event(k.MOUSEEVENTF_LEFTUP, 0, 0)
    finally:
        win32api.SetCursorPos(cursor)


def verify(window):
    assert gui.GetWindowText(window) == TITLE
    pid = win32process.GetWindowThreadProcessId(window)[1]
    assert executable_name(pid) == "msedge.exe"
    desk = Desktop(pid)
    tray = gui.FindWindow(CLASS, None)
    assert tray
    tray_pid = win32process.GetWindowThreadProcessId(tray)[1]
    mods, vk = parse_key(load()["request_key"])
    assert vk not in (4, 5, 6), "Run this replay with a keyboard invocation chord"
    invoke = [key for bit, key in ((1,18), (2,17), (4,16), (8,91)) if mods & bit] + [vk]
    report = {}

    def field(label, control=50004):
        gui.SetForegroundWindow(window)
        u = desk.automation
        # Labels also occur as page text. Select the actual Edge input.
        condition = u.CreateAndCondition(u.CreatePropertyCondition(uia.UIA_ControlTypePropertyId, control),
                                         u.CreatePropertyCondition(uia.UIA_NamePropertyId, label))
        element = u.ElementFromHandle(window).FindFirst(4, condition)
        assert element
        element.SetFocus()
        wait(lambda: gui.GetForegroundWindow() == window and u.CompareElements(element, u.GetFocusedElement()),
             "Edge field focus")
        time.sleep(.25)

    def open_and_read(expected, menu=False, fresh_copy=False, taskbar_focus=False):
        before = user32.GetClipboardSequenceNumber()
        if menu:
            if taskbar_focus:
                taskbar = gui.FindWindow("Shell_TrayWnd", None)
                gui.SetForegroundWindow(taskbar)
                wait(lambda: gui.GetForegroundWindow() == taskbar, "taskbar focus")
                time.sleep(.2)
            tray_item(tray)
        else:
            chord(window, *invoke)
        def foreground_tool():
            w = gui.GetForegroundWindow()
            return w if w and gui.GetWindowText(w) == TOOL and win32process.GetWindowThreadProcessId(w)[1] == tray_pid else None
        tool = wait(foreground_tool, "manual tool foreground")
        opened_at = user32.GetClipboardSequenceNumber()
        assert (opened_at != before) == fresh_copy, "unexpected clipboard sequence at tool open"
        # Read the tool's actual editable input after adding a marker to its end.
        # A blank control now produces a verifiable new copy rather than stale data.
        chord(tool, 17, 35)
        assert send(tool, "Z")
        chord(tool, 17, 65)
        chord(tool, 17, 67)
        wait(lambda: user32.GetClipboardSequenceNumber() != opened_at, "fresh copy from test tool")
        win32clipboard.OpenClipboard()
        try:
            owner = win32clipboard.GetClipboardOwner()
            assert owner and win32process.GetWindowThreadProcessId(owner)[1] == tray_pid
            assert win32clipboard.GetClipboardData(13) in (expected + "Z", expected + "Z\r\n")
        finally:
            win32clipboard.CloseClipboard()
            if gui.GetForegroundWindow() == tool:
                assert send_keys(tool, [(27, 0, 0), (27, 0, 2)])
        wait(lambda: not gui.IsWindow(tool), "tool closed")

    for label, selected, menu in (("hotkey_selected", True, False), ("hotkey_blank", False, False),
                                  ("tray_selected", True, True), ("tray_blank", False, True)):
        field("Clipboard marker")
        chord(window, 17, 65)
        chord(window, 17, 67)
        field("Read-only selection")
        if selected:
            chord(window, 17, 65)
        else:
            chord(window, 35)
        assert desk.snapshot(True) is None
        expected = TEXT if selected else ""
        assert desk.manual_selection(desk.manual_target()) == expected
        open_and_read(expected, menu, taskbar_focus=label == "tray_selected")
        report[label] = {"tool_source": expected, "clipboard_unchanged_at_open": True}
        if label == "tray_selected":
            report[label]["taskbar_had_focus"] = True
    for label, selected in (("Copy selection", True), ("Copy empty", False)):
        field("Clipboard marker")
        chord(window, 17, 65)
        chord(window, 17, 67)
        field(label, 50000)
        target = desk.manual_target()
        assert target.control and desk.snapshot(True) is None and desk.manual_selection(target) is None
        expected = TEXT if selected else ""
        open_and_read(expected, fresh_copy=selected)
        report[label] = {"tool_source": expected, "clipboard_changed_at_open": selected}
    field("Editable draft")
    chord(window, 17, 35)
    report["inline"] = installed("msedge.exe")
    chord(window, 17, 65)
    draft = desk.snapshot(True)
    assert getattr(draft, "text", "") == report["inline"]["after_prediction"].replace("|", "")
    assert send(window, "Our ofice is ope。我们使用机器习模型。")
    report["inline_automatic"] = installed("msedge.exe", automatic=True)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    (ROOT/".cache").mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="edge-manual-", dir=ROOT/".cache"))
    page = folder/"fixture.html"
    page.write_text(f'<meta charset=utf-8><title>{TITLE}</title><textarea cols="64" aria-label="Editable draft">'
                    f'Our ofice is open。我们使用机器习模型。</textarea><textarea readonly aria-label="Read-only selection">{TEXT}'
                    f'</textarea><textarea readonly aria-label="Clipboard marker">{MARKER}</textarea>'
                    '<button aria-label="Copy selection" onfocus="const r=document.createRange();'
                    'r.selectNodeContents(this);getSelection().removeAllRanges();getSelection().addRange(r)">'
                    f'{TEXT}</button><button aria-label="Copy empty" onfocus="getSelection().removeAllRanges()">Empty</button>', "utf8")
    assert not gui.FindWindow(None, TITLE), "Close the existing verification window first"
    edge = Path(os.environ["ProgramFiles(x86)"])/"Microsoft/Edge/Application/msedge.exe"
    subprocess.Popen([str(edge), "--no-first-run", "--disable-sync", "--no-default-browser-check",
                      "--user-data-dir=" + str(folder/"profile"), "--app=" + page.as_uri()])
    w = wait(lambda: gui.FindWindow(None, TITLE), "Edge test window")
    try:
        data = verify(w)
        args.output.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf8")
    finally:
        if gui.IsWindow(w) and gui.GetWindowText(w) == TITLE:
            gui.PostMessage(w, k.WM_CLOSE, 0, 0)
