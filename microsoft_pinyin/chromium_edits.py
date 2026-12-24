"""Corroborate a missed Chromium insertion using text-free Windows event metadata."""
import ctypes as C
from ctypes import wintypes as W
from collections import deque
import time
from typing import NamedTuple

import comtypes
from comtypes.automation import VARIANT
import win32gui

from .desktop import chromium_editor, uia

# IAccessible2 text insertion/removal and MSAA EVENT_OBJECT_VALUECHANGE.
INSERTED, REMOVED, VALUE_CHANGED = 0x11E, 0x11F, 0x800E
CLIENT = -4
MAX_AGE = .45
SKIP_OWN_PROCESS = 2
CALLBACK = C.WINFUNCTYPE(None,W.HANDLE,W.DWORD,W.HWND,W.LONG,W.LONG,W.DWORD,W.DWORD)
user32 = C.WinDLL("user32")
user32.SetWinEventHook.argtypes = [W.DWORD,W.DWORD,W.HMODULE,CALLBACK,W.DWORD,W.DWORD,W.DWORD]
user32.SetWinEventHook.restype = W.HANDLE
user32.UnhookWinEvent.argtypes = [W.HANDLE]
ticks = C.WinDLL("kernel32").GetTickCount
ticks.restype = W.DWORD
object_from_event = C.OleDLL("oleacc").AccessibleObjectFromEvent
object_from_event.argtypes = [W.HWND,W.DWORD,W.DWORD,C.POINTER(C.POINTER(uia.IAccessible)),C.POINTER(VARIANT)]


class EditEvent(NamedTuple):
    when: float
    root: int
    hwnd: int
    child: int
    kind: int


def event_element(automation, hwnd, child):
    obj, index = C.POINTER(uia.IAccessible)(), VARIANT()
    object_from_event(hwnd,CLIENT,child,C.byref(obj),C.byref(index))
    return automation.ElementFromIAccessible(obj,index.value)


def bounds(node):
    box = node.CurrentBoundingRectangle
    return box.left,box.top,box.right,box.bottom


class ChromiumEdits:
    def __init__(self, only_pid=None):
        self.events = deque(maxlen=32)
        self.since = 0.
        self.only_pid = only_pid or 0
        self.hooks = []
        self.callback = CALLBACK(self.observe)

    def start(self):
        if self.hooks:
            return
        self.hooks = [user32.SetWinEventHook(first,last,None,self.callback,self.only_pid,0,SKIP_OWN_PROCESS)
                      for first,last in ((INSERTED,REMOVED),(VALUE_CHANGED,VALUE_CHANGED))]
        if not all(self.hooks):
            self.close()

    def observe(self, hook, event, hwnd, obj, child, thread, stamp):
        if not hwnd or obj != CLIENT:
            return
        try:
            root = win32gui.GetForegroundWindow()
            if not root or win32gui.GetAncestor(hwnd,2)!=root or not win32gui.GetClassName(root).startswith("Chrome_WidgetWin_"):
                return
        except win32gui.error:
            return
        age = ((ticks()-stamp) & 0xffffffff) / 1000
        when = time.monotonic()-age
        if age <= MAX_AGE and when >= self.since:
            self.events.append(EditEvent(when,root,hwnd,child,event))

    def clear(self):
        self.events.clear()
        self.since = time.monotonic()

    def confirms(self, desktop, state, now, *, rolling=False):
        while self.events and now-self.events[0].when > MAX_AGE:
            self.events.popleft()
        recent = [e for e in reversed(self.events) if e.root==state.window and now-e.when<=MAX_AGE]
        change = next((e for e in recent if e.kind in (INSERTED,REMOVED)),None)
        if not change or change.kind!=INSERTED:
            return False
        value = next((e for e in recent if e.hwnd==change.hwnd and e.kind==VALUE_CHANGED),None)
        if rolling and any(e.kind==REMOVED and e.hwnd==change.hwnd for e in recent):
            return False
        if not value:
            return False
        automation = desktop.automation
        try:
            focused = automation.GetFocusedElement()
            if (not focused or tuple(focused.GetRuntimeId())!=state.control or not focused.CurrentHasKeyboardFocus
                    or focused.CurrentIsPassword or not chromium_editor(focused)):
                return False
            editor = event_element(automation,value.hwnd,value.child)
            if (not editor or editor.CurrentControlType!=focused.CurrentControlType or not editor.CurrentHasKeyboardFocus
                    or editor.CurrentIsPassword or editor.CurrentProcessId!=focused.CurrentProcessId
                    or bounds(editor)!=bounds(focused)):
                return False
            # The native UIA and MSAA views have different runtime IDs. In Electron
            # the insertion can belong to a paragraph beneath the focused edit.
            node = editor if change.child==value.child else event_element(automation,change.hwnd,change.child)
            for _ in range(32):
                if not node: break
                if automation.CompareElements(node,editor):
                    # Cross-process accessibility calls may outlive the observation.
                    return (win32gui.GetForegroundWindow()==state.window and desktop.snapshot()==state
                            and change.when>=self.since and time.monotonic()-change.when<=MAX_AGE)
                if node.CurrentControlType in (uia.UIA_EditControlTypeId,uia.UIA_WindowControlTypeId,uia.UIA_DocumentControlTypeId) or node.CurrentIsPassword:
                    break
                node = automation.RawViewWalker.GetParentElement(node)
        except (comtypes.COMError,OSError,ValueError,TypeError,AttributeError):
            pass
        return False

    def close(self):
        for hook in self.hooks:
            if hook: user32.UnhookWinEvent(hook)
        self.hooks = []
        self.clear()
