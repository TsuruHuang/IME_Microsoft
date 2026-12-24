"""Read a bounded caret range through the foreground editor's UI Automation provider."""
import ctypes as C
from ctypes import wintypes as W
from dataclasses import dataclass, field
import os
import math
import re
import time

import comtypes
from comtypes.client import CreateObject, GetModule
import win32gui
import win32process

uia = GetModule("UIAutomationCore.dll")
user32 = C.WinDLL("user32", use_last_error=True)


@dataclass(frozen=True)
class Caret:
    window: int
    control: tuple
    rect: tuple
    left: str
    right: str
    composing: str
    chromium: bool
    # UIA character units from the end of the captured right text to the editor end.
    tail_distance: int | None = 0
    head_distance: int | None = 0
    word_body: bool = False


@dataclass(frozen=True)
class SelectedText:
    window: int
    control: tuple
    rect: tuple
    text: str
    span: object = field(compare=False, repr=False)
    composing: str = ""

    def same_range(self, other):
        if not isinstance(other, SelectedText) or (self.window,self.control,self.text)!=(other.window,other.control,other.text):
            return False
        try:
            return all(self.span.CompareEndpoints(i,other.span,i)==0 for i in (0,1))
        except STALE_TARGET:
            return False


def bounded_selection(selection, bounds, element, chromium):
    if selection.CompareEndpoints(0, bounds, 0) < 0:
        return None
    span = selection.Clone()
    if span.CompareEndpoints(1, bounds, 1) > 0:
        # Chromium may put the selection end at a closing DOM node.
        rects = span.GetBoundingRectangles()
        box = element.CurrentBoundingRectangle
        if (not chromium or not rects or len(rects) % 4 or
                any(not (box.left-2 <= x <= box.right+2 and box.top-2 <= y <= box.bottom+2)
                    for x, y in zip(rects[::4], rects[1::4]))):
            return None
        span.MoveEndpointByRange(1, bounds, 1)
    return span


def executable_name(pid):
    # A limited-query handle works for both 32-bit and 64-bit foreground apps.
    import win32api
    handle = win32api.OpenProcess(0x1000, False, pid)
    try:
        size = W.DWORD(32768)
        path = C.create_unicode_buffer(size.value)
        query = C.windll.kernel32.QueryFullProcessImageNameW
        if query(W.HANDLE(int(handle)), 0, path, C.byref(size)):
            return os.path.basename(path.value).casefold()
        return ""
    finally:
        handle.Close()


def chromium_editor(element):
    control = element.CurrentControlType
    if control == uia.UIA_EditControlTypeId:
        return True
    if control not in (uia.UIA_GroupControlTypeId, uia.UIA_ComboBoxControlTypeId) or element.CurrentFrameworkId != "Chrome":
        return False
    app = executable_name(element.CurrentProcessId)
    if control == uia.UIA_GroupControlTypeId:
        return app == "qq.exe" and {"ProseMirror", "ExEditor-qq-msg-editor"} <= set(element.CurrentClassName.split())
    return app == "antigravity.exe" and element.CurrentName == "Message input" and element.CurrentAriaRole == "combobox"


@dataclass(frozen=True)
class ManualTarget:
    window: int
    pid: int
    control: tuple | None
    focus_hwnd: int | None = None


def is_tray_surface(window):
    try:
        return bool(window and win32gui.GetClassName(window) in {
            "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "NotifyIconOverflowWindow", "TopLevelWindowForOverflowXamlIsland"})
    except win32gui.error:
        return False


def tail_distance(segment, bounds, hint=None, *, endpoint=1):
    """Measure provider character units to this editor edge without fetching its text."""
    direction = 1 if endpoint==1 else -1
    if segment.CompareEndpoints(endpoint,bounds,endpoint) == 0:
        return 0
    started = time.monotonic()
    def advance(units):
        probe = segment.Clone()
        moved = direction*probe.MoveEndpointByUnit(endpoint,0,direction*units)
        return moved, direction*probe.CompareEndpoints(endpoint,bounds,endpoint)
    if hint:
        moved, order = advance(hint)
        if order == 0:
            return moved
    limit = 8192
    moved, order = advance(limit)
    while order < 0 and moved == limit and time.monotonic() - started < .032 and limit < 0x7fffffff:
        limit = min(0x7fffffff, limit * 4)
        moved, order = advance(limit)
    if order == 0:
        return moved
    if order < 0:
        # Slow or incomplete providers can retry on a later snapshot.
        return None
    # Chromium ranges can cross out of the editor. Locate its own end using
    # comparisons only. The DOM closing boundary can lie between character stops.
    lo, hi = 0, moved
    while hi - lo > 1:
        mid = (lo + hi) // 2
        _, order = advance(mid)
        if order == 0:
            return mid
        if order < 0:
            lo = mid
        else:
            hi = mid
    return hi


# UIA and Win32 can both lose a control between two calls.
STALE_TARGET = (comtypes.COMError, OSError, ValueError, AttributeError, TypeError, win32gui.error)


class Desktop:
    def __init__(self, only_pid=None):
        self.only_pid = only_pid
        self.owner = None
        self.head_hint = self.tail_hint = None
        self.automation = CreateObject(uia.CUIAutomation8, interface=uia.IUIAutomation)
        timeouts = self.automation.QueryInterface(uia.IUIAutomation2)
        timeouts.ConnectionTimeout = 250
        timeouts.TransactionTimeout = 350

    def manual_target(self):
        """Identify the foreground app even when its accessibility provider is absent."""
        try:
            window = win32gui.GetForegroundWindow()
            if not window or is_tray_surface(window):
                return None
            thread, pid = win32process.GetWindowThreadProcessId(window)
            if self.only_pid not in (None, pid) or pid == os.getpid():
                return None
        except win32gui.error:
            return None
        control = None
        try:
            e = self.automation.GetFocusedElement()
            if e and e.CurrentHasKeyboardFocus:
                if e.CurrentIsPassword or not e.CurrentIsEnabled:
                    return None
                if e.CurrentProcessId == pid:
                    control = tuple(e.GetRuntimeId())
        except (comtypes.COMError, OSError, ValueError, AttributeError, win32gui.error):
            pass
        native = None
        if not control:
            # Custom controls can expose a Win32 focus HWND without a usable UIA element.
            info = GuiThreadInfo(size=C.sizeof(GuiThreadInfo))
            try:
                if (user32.GetGUIThreadInfo(thread, C.byref(info)) and info.focus
                        and win32gui.GetAncestor(info.focus, 2) == window
                        and win32process.GetWindowThreadProcessId(info.focus)[1] == pid):
                    cls = win32gui.GetClassName(info.focus).lower()
                    if not win32gui.IsWindowEnabled(info.focus) or (
                            (cls == "edit" or cls.startswith("richedit")) and win32gui.GetWindowLong(info.focus, -16) & 0x20):
                        return None
                    native = info.focus
            except win32gui.error:
                pass
        if window == win32gui.GetForegroundWindow():
            return ManualTarget(window, pid, control, native)
        return None

    def manual_selection(self, target):
        """Read only a current selection. None allows a fresh Copy; an empty string opens a blank tool."""
        if self.manual_target() != target:
            return ""
        try:
            console = win32gui.GetClassName(target.window) in ("ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS")
            if not target.control:
                return None if target.focus_hwnd and not console else ""
            e = self.automation.GetFocusedElement()
            if (not e or e.CurrentIsPassword or not e.CurrentHasKeyboardFocus or
                    e.CurrentProcessId != target.pid or tuple(e.GetRuntimeId()) != target.control):
                return ""
            obj = e.GetCurrentPattern(uia.UIA_TextPatternId)
            if not obj:
                # Ctrl+C is an interrupt in a console without a selection.
                if console:
                    return ""
                return None
            pattern = obj.QueryInterface(uia.IUIAutomationTextPattern)
            ranges = pattern.GetSelection()
            if ranges.Length != 1:
                return ""
            span = ranges.GetElement(0)
            bounds = pattern.DocumentRange
            span = bounded_selection(span, bounds, e, win32gui.GetClassName(target.window).startswith("Chrome_WidgetWin_"))
            if not span or span.CompareEndpoints(0, span, 1) == 0:
                return ""
            text = span.GetText(1202)
            return text if 0 < len(text) <= 600 and self.manual_target() == target else ""
        except (comtypes.COMError, OSError, ValueError, AttributeError, win32gui.error):
            return ""

    def read(self, include_selection=False):
        window = win32gui.GetForegroundWindow()
        if not window:
            return None
        pid = win32process.GetWindowThreadProcessId(window)[1]
        if pid == os.getpid() or (self.only_pid is not None and self.only_pid != pid):
            return None
        e = self.automation.GetFocusedElement()
        if (not e or e.CurrentProcessId != pid or e.CurrentIsPassword or not e.CurrentIsEnabled
                or not e.CurrentHasKeyboardFocus):
            return None
        chromium = win32gui.GetClassName(window).startswith("Chrome_WidgetWin_")
        if chromium:
            if not chromium_editor(e):
                return None
        elif e.CurrentControlType not in (50004, 50030):
            return None
        identity = (window, tuple(e.GetRuntimeId()))
        if self.owner != identity:
            self.head_hint = self.tail_hint = None
            node = e
            while node and not node.CurrentNativeWindowHandle:
                node = self.automation.ControlViewWalker.GetParentElement(node)
            if not node or win32gui.GetAncestor(node.CurrentNativeWindowHandle, 2) != window:
                self.owner = None
                return None
            self.owner = identity
        # Word exposes the selection via TextPattern and hosts Pinyin preedit
        # in the native candidate UI. Restrict the fallback to its document HWND.
        word_body = (e.CurrentControlType==uia.UIA_DocumentControlTypeId and e.CurrentClassName=="_WwG"
                     and win32gui.GetClassName(window)=="OpusApp" and executable_name(pid)=="winword.exe")
        obj = e.GetCurrentPattern(uia.UIA_TextEditPatternId)
        if not obj and not word_body:
            return None
        if word_body and (not e.CurrentNativeWindowHandle or
                win32gui.GetAncestor(e.CurrentNativeWindowHandle,2)!=window):
            return None
        if word_body:
            from .ime_window import NativeCandidates
            if not hasattr(self,"word_candidates"):
                self.word_candidates = NativeCandidates(self.automation)
            if self.word_candidates.find():
                return None
        editor = obj.QueryInterface(uia.IUIAutomationTextEditPattern) if obj else None
        text = e.GetCurrentPattern(uia.UIA_TextPatternId).QueryInterface(uia.IUIAutomationTextPattern)
        selection = text.GetSelection()
        # NTQQ reports a selection on a toolbar icon while its focused editor is empty.
        # Use only its empty document as a baseline, never the unrelated selection.
        if (chromium and e.CurrentControlType == uia.UIA_GroupControlTypeId
                and "is-empty" in e.CurrentClassName.split() and not text.DocumentRange.GetText(4).strip("\r\n\u200b")
                and window == win32gui.GetForegroundWindow()):
            return Caret(window, identity[1], (0, 0, 0, 0), "", "", "", True)
        if selection.Length != 1:
            return None
        caret = selection.GetElement(0)
        if caret.GetAttributeValue(uia.UIA_IsReadOnlyAttributeId) is not False:
            return None
        rect = caret.GetBoundingRectangles()
        valid_rect = len(rect) >= 4 and all(math.isfinite(n) for n in rect[:4]) and rect[3] >= 1
        bounds = text.DocumentRange
        if caret.CompareEndpoints(0,caret,1):
            if not include_selection or not valid_rect or (not chromium and editor and editor.GetActiveComposition()):
                return None
            span = bounded_selection(caret, bounds, e, chromium)
            if not span:
                return None
            selected=span.GetText(1202)
            if not selected.strip() or len(selected)>600 or window!=win32gui.GetForegroundWindow():
                return None
            return SelectedText(window,identity[1],tuple(round(n) for n in rect[-4:]),selected,span)
        if chromium:
            # Empty contenteditables may expose their placeholder as text.
            # Inspect a bounded prefix of this editor only.
            name = e.CurrentName[:128]
            sample = bounds.GetText(len(name) + 3).rstrip("\r\n")
            if not sample or sample == name:
                return Caret(window, identity[1], (0, 0, 0, 0), "", "", "", True)
        if not valid_rect or (chromium and rect[2] > 8):
            return None
        composition = None if chromium or not editor else editor.GetActiveComposition()
        anchor = composition if composition else caret
        before = anchor.CompareEndpoints(0, bounds, 0) < 0
        after = anchor.CompareEndpoints(1, bounds, 1) > 0
        if before or after:
            # ProseMirror can report a degenerate caret at its paragraph's
            # closing DOM boundary, beyond the range's last text character.
            box = e.CurrentBoundingRectangle
            if (not chromium or composition or before == after or
                    not (box.left <= rect[0] <= box.right and box.top <= rect[1] <= box.bottom)):
                return None
            anchor = bounds.Clone()
            anchor.MoveEndpointByRange(1 if before else 0, bounds, 0 if before else 1)
        left, right = anchor.Clone(), anchor.Clone()
        left.MoveEndpointByRange(1, anchor, 0)
        left.MoveEndpointByUnit(0, 0, -256)
        right.MoveEndpointByRange(0, anchor, 1)
        right.MoveEndpointByUnit(1, 0, 64)
        # Chromium ranges can move beyond a contenteditable into its enclosing
        # web document. Clamp both endpoints before requesting even one character.
        if left.CompareEndpoints(0, bounds, 0) < 0:
            left.MoveEndpointByRange(0, bounds, 0)
        if right.CompareEndpoints(1, bounds, 1) > 0:
            right.MoveEndpointByRange(1, bounds, 1)
        self.head_hint = tail_distance(left,bounds,self.head_hint,endpoint=0)
        self.tail_hint = tail_distance(right, bounds, self.tail_hint)
        if window != win32gui.GetForegroundWindow():
            return None
        return Caret(window, tuple(e.GetRuntimeId()), tuple(round(n) for n in rect[:4]),
                     left.GetText(512), right.GetText(128), composition.GetText(65) if composition else "", chromium,
                     self.tail_hint, self.head_hint, word_body)

    def focused_editor(self, target):
        """Resolve only the original editable element. Never follow focus to a sibling."""
        if target.window != win32gui.GetForegroundWindow():
            return None
        field = self.automation.GetFocusedElement()
        if (not field or tuple(field.GetRuntimeId()) != target.control or not field.CurrentHasKeyboardFocus
                or field.CurrentIsPassword or not field.CurrentIsEnabled
                or field.CurrentProcessId != win32process.GetWindowThreadProcessId(target.window)[1]):
            return None
        return field

    def submit(self, target, field, value, span=None, source=None):
        """Check the final selection on the bound field immediately before dispatch."""
        try:
            live = self.focused_editor(target)
            if not live or not self.automation.CompareElements(field,live):
                return False
            pattern = live.GetCurrentPattern(uia.UIA_TextPatternId).QueryInterface(uia.IUIAutomationTextPattern)
            selected = pattern.GetSelection()
            if selected.Length != 1:
                return False
            actual = selected.GetElement(0)
            if actual.GetAttributeValue(uia.UIA_IsReadOnlyAttributeId) is not False:
                return False
            if span is None:
                if actual.CompareEndpoints(0,actual,1) or self.snapshot() != target:
                    return False
            else:
                actual = bounded_selection(actual,pattern.DocumentRange,live,
                    win32gui.GetClassName(target.window).startswith("Chrome_WidgetWin_"))
                if (not actual or actual.GetText(2*len(source)+2)!=source or
                        any(actual.CompareEndpoints(i,span,i) for i in (0,1))):
                    return False
            if not self.focused_editor(target):
                return False
            return send(target.window,value,editor=live)
        except STALE_TARGET:
            return False

    def insert(self, target, value):
        try:
            field = self.focused_editor(target)
            return bool(field and self.submit(target,field,value))
        except STALE_TARGET:
            return False

    def prior_anchor_matches(self, old, current):
        """For a distant caret move, read only a small sample at the old offset."""
        try:
            e = self.focused_editor(current)
            if not e or old.head_distance is None:
                return False
            text = e.GetCurrentPattern(uia.UIA_TextPatternId).QueryInterface(uia.IUIAutomationTextPattern)
            bounds = text.DocumentRange
            sample = bounds.Clone()
            sample.MoveEndpointByRange(1,bounds,0)
            offset = old.head_distance + max(0,len(old.left)-24)
            expected = old.left[-24:]+old.right[:24]
            if not expected or sample.MoveEndpointByUnit(1,0,offset)!=offset:
                return False
            sample.MoveEndpointByRange(0,sample,1)
            if sample.MoveEndpointByUnit(1,0,len(expected))!=len(expected) or sample.CompareEndpoints(1,bounds,1)>0:
                return False
            return sample.GetText(100)==expected and self.snapshot()==current
        except STALE_TARGET:
            return False

    def replace_prefix(self, old, prefix, replacement, trailing=""):
        from_selection=isinstance(old,SelectedText)
        if from_selection:
            if not old.text.endswith(prefix+trailing) or not old.same_range(self.snapshot(include_selection=True)):
                return False
        elif self.snapshot()!=old or not old.left.endswith(prefix+trailing):
            return False
        try:
            field = self.focused_editor(old)
            if not field:
                return False
            text = field.GetCurrentPattern(uia.UIA_TextPatternId).QueryInterface(uia.IUIAutomationTextPattern)
            span = text.GetSelection().GetElement(0).Clone()
            bounds = old.span if from_selection else text.DocumentRange
            if from_selection:
                span.MoveEndpointByRange(0,span,1)
            if span.CompareEndpoints(1, bounds, 1) > 0:
                span = bounds.Clone()
                span.MoveEndpointByRange(0, bounds, 1)
            if trailing:
                span.MoveEndpointByUnit(0,0,-len(trailing))
                if span.CompareEndpoints(0,bounds,0)<0 or span.GetText(len(trailing)+1)!=trailing:
                    return False
                span.MoveEndpointByRange(1,span,0)
            span.MoveEndpointByUnit(0, 0, -len(prefix))
            if span.CompareEndpoints(0, bounds, 0) < 0:
                return False
            if span.GetText(len(prefix) + 1) != prefix:
                return False
            live = self.snapshot(include_selection=from_selection)
            if not (old.same_range(live) if from_selection else live==old):
                return False
            span.Select()
            # Chrome/Electron apply the selection asynchronously. Check the
            # selected text and its position before replacing the literal prefix.
            start=time.monotonic()
            deadline=start+(.65 if old.window and win32gui.GetClassName(old.window).startswith("Chrome_WidgetWin_") else .32)
            retried=False
            while time.monotonic() < deadline:
                if (win32gui.GetForegroundWindow() != old.window or
                        not self.automation.CompareElements(field, self.automation.GetFocusedElement())):
                    return False
                selected = text.GetSelection()
                if selected.Length == 1:
                    actual = selected.GetElement(0)
                    if (actual.CompareEndpoints(1,span,1)>0 and span.CompareEndpoints(1,text.DocumentRange,1)==0
                            and actual.CompareEndpoints(0,span,0)==0 and actual.GetText(len(prefix)+1)==prefix
                            and win32gui.GetClassName(old.window).startswith("Chrome_WidgetWin_")):
                        # A complete field selection may end at Chromium's closing DOM boundary.
                        # Reuse the reader's validated, editor-clamped range only in this case.
                        live=self.snapshot(include_selection=True)
                        if (isinstance(live,SelectedText) and (live.window,live.control)==(old.window,old.control)
                                and live.text==prefix):
                            actual=live.span
                    if (actual.GetText(len(prefix)+1) == prefix and
                            actual.CompareEndpoints(0, span, 0) == 0 and actual.CompareEndpoints(1,span,1)==0):
                        if not self.submit(old,field,replacement,actual,prefix):
                            return False
                        if trailing and not from_selection:
                            self.restore_caret(old, prefix, replacement, trailing, text)
                        return True
                if not retried and time.monotonic()-start>=.12:
                    retried=True
                    live=self.snapshot(include_selection=from_selection)
                    unchanged=(old.same_range(live) if from_selection else live==old)
                    if unchanged and span.GetText(len(prefix)+1)==prefix:
                        # A click on a nonactivating popup can leave Chromium's
                        # renderer ignoring the first UIA Select. Only retry that
                        # selection while the exact original field/range is live.
                        field.SetFocus()
                        if win32gui.GetForegroundWindow()!=old.window or not self.automation.CompareElements(
                                field,self.automation.GetFocusedElement()):
                            return False
                        confirmed=self.snapshot(include_selection=from_selection)
                        if (old.same_range(confirmed) if from_selection else confirmed==old):
                            span.Select()
                time.sleep(.015)
            return False
        except STALE_TARGET:
            return False

    def selection_context(self, target):
        """Anchor the expected replacement just outside the original selection."""
        if not target.same_range(self.snapshot(include_selection=True)):
            return None
        field = self.focused_editor(target)
        if not field:
            return None
        text = field.GetCurrentPattern(uia.UIA_TextPatternId).QueryInterface(uia.IUIAutomationTextPattern)
        bounds = text.DocumentRange
        left, right = target.span.Clone(), target.span.Clone()
        left.MoveEndpointByRange(1,target.span,0)
        left.MoveEndpointByUnit(0,0,-33)
        right.MoveEndpointByRange(0,target.span,1)
        right.MoveEndpointByUnit(1,0,33)
        if left.CompareEndpoints(0,bounds,0)<0: left.MoveEndpointByRange(0,bounds,0)
        if right.CompareEndpoints(1,bounds,1)>0: right.MoveEndpointByRange(1,bounds,1)
        return left,left.GetText(68),right.GetText(68)

    def recover_native_caret(self, original, state, still_idle):
        """A Codex rerender can collapse the selection to the end after IME commit."""
        window,control = original.window,original.control
        right,distance = original.right,original.tail_distance
        original_offset = original.head_distance+len(original.left)
        if (not right or distance is None or not state or not isinstance(state,Caret)
                or (state.window,state.control)!=(window,control) or not state.chromium
                or state.composing or state.right or state.tail_distance!=0 or not still_idle()):
            return False
        try:
            field=self.automation.GetFocusedElement()
            if ("ProseMirror" not in field.CurrentClassName.split() or
                    executable_name(field.CurrentProcessId) not in ("codex.exe","chatgpt.exe")):
                return False
            text=field.GetCurrentPattern(uia.UIA_TextPatternId).QueryInterface(uia.IUIAutomationTextPattern)
            bounds=text.DocumentRange
            suffix=bounds.Clone()
            suffix.MoveEndpointByRange(0,bounds,1)
            if distance:
                if suffix.MoveEndpointByUnit(0,0,-distance)!=-distance:
                    return False
                suffix.MoveEndpointByRange(1,suffix,0)
            suffix.MoveEndpointByUnit(0,0,-len(right))
            if suffix.CompareEndpoints(0,bounds,0)<0 or suffix.GetText(len(right)*2+2)!=right:
                return False
            caret=suffix.Clone()
            caret.MoveEndpointByRange(1,caret,0)
            nearby=caret.Clone()
            # Use a bounded local prefix. Empty prefix has to be the document start.
            anchor=original.left[-80:]
            nearby.MoveEndpointByUnit(0,0,-len(anchor)-32)
            if nearby.CompareEndpoints(0,bounds,0)<0:
                nearby.MoveEndpointByRange(0,bounds,0)
            observed=nearby.GetText(226)
            absolute=tail_distance(caret,bounds,original_offset,endpoint=0)
            if absolute is None or not 1<=absolute-original_offset<=32:
                return False
            added=absolute-original_offset
            if (not observed[:-added].endswith(anchor) or not re.fullmatch(r"[\u3400-\u9fff]+",observed[-added:])
                    or len(observed)<len(anchor)+added):
                return False
            if self.snapshot()!=state or not still_idle():
                return False
            caret.Select()
            verified=self.snapshot()
            if (verified and (verified.window,verified.control)==(window,control)
                    and verified.left.endswith(anchor+observed[-added:]) and verified.right==right
                    and verified.tail_distance==distance):
                return "已读回句中光标"
            return "已请求恢复句中光标"
        except STALE_TARGET:
            return False

    def selection_matches(self, target, anchor, before, after, state):
        """Verify every expected character, including rewrites longer than a caret snapshot."""
        if (not isinstance(state,Caret) or state.composing or
                (state.window,state.control)!=(target.window,target.control)):
            return False
        field=self.focused_editor(target)
        if not field:return False
        text=field.GetCurrentPattern(uia.UIA_TextPatternId).QueryInterface(uia.IUIAutomationTextPattern)
        selection=text.GetSelection()
        if selection.Length!=1: return False
        caret=selection.GetElement(0)
        if caret.CompareEndpoints(0,caret,1): return False
        left=caret.Clone()
        left.MoveEndpointByRange(0,anchor,0)
        if left.CompareEndpoints(0,text.DocumentRange,0)<0: return False
        right=caret.Clone()
        right.MoveEndpointByUnit(1,0,len(after))
        if right.CompareEndpoints(1,text.DocumentRange,1)>0: right.MoveEndpointByRange(1,text.DocumentRange,1)
        return (left.GetText(len(before)*2+2)==before and right.GetText(len(after)*2+2)==after
                and win32gui.GetForegroundWindow()==target.window)

    def replace_selection(self, target, replacement):
        if not target.same_range(self.snapshot(include_selection=True)):
            return False
        try:
            field = self.focused_editor(target)
            if field and target.same_range(self.snapshot(include_selection=True)):
                return self.submit(target,field,replacement,target.span,target.text)
        except STALE_TARGET:
            pass
        return False

    def restore_caret(self, old, source, replacement, trailing, pattern):
        expected=(old.left[:-len(source+trailing)]+replacement)[-96:]
        deadline=time.monotonic()+.35
        while time.monotonic()<deadline:
            state=self.snapshot()
            if state and (state.control,state.window)==(old.control,old.window):
                if state.left.endswith(expected) and (trailing+old.right).startswith(state.right):
                    current=pattern.GetSelection().GetElement(0)
                    current.MoveEndpointByUnit(1,0,len(trailing))
                    if (current.CompareEndpoints(1,pattern.DocumentRange,1)<=0 and
                            current.GetText(len(trailing)+1)==trailing and self.snapshot()==state):
                        current.MoveEndpointByRange(0,current,1)
                        current.Select()
                    return
            elif win32gui.GetForegroundWindow()!=old.window:
                return
            time.sleep(.012)

    def snapshot(self, include_selection=False):
        try:
            return self.read(include_selection)
        except (comtypes.COMError, OSError, ValueError, AttributeError, TypeError, win32gui.error):
            # The foreground window can disappear while its UIA provider is being queried.
            return None


class Keyboard(C.Structure):
    _fields_ = [("vk", W.WORD), ("scan", W.WORD), ("flags", W.DWORD),
                ("time", W.DWORD), ("extra", C.c_size_t)]


class Mouse(C.Structure):
    _fields_ = [("x", W.LONG), ("y", W.LONG), ("data", W.DWORD), ("flags", W.DWORD),
                ("time", W.DWORD), ("extra", C.c_size_t)]


class Event(C.Union):
    _fields_ = [("keyboard", Keyboard), ("mouse", Mouse)]


class Input(C.Structure):
    _fields_ = [("kind", W.DWORD), ("event", Event)]


class GuiThreadInfo(C.Structure):
    _fields_ = [("size", W.DWORD), ("flags", W.DWORD),
                *[(name,W.HWND) for name in ("active","focus","capture","menu","move","caret")],
                ("rect",W.RECT)]


def send(window, text=None, *, editor=None):
    try:
        return _send(window,text,editor)
    except STALE_TARGET:
        return False


def _send(window, text, editor):
    # The callers have just rechecked the exact control, text, selection and caret.
    # Submit each complete sequence in one OS input batch, without the clipboard.
    if not window or window != win32gui.GetForegroundWindow():
        return False
    if text is None:
        keys = [(0x1B, 0, 0), (0x1B, 0, 2)]
    else:
        thread,pid = win32process.GetWindowThreadProcessId(window)
        info=GuiThreadInfo()
        info.size=C.sizeof(info)
        if not user32.GetGUIThreadInfo(thread,C.byref(info)):
            return False
        if editor is not None and editor.CurrentNativeWindowHandle:
            bound=editor.CurrentNativeWindowHandle
            if bound!=info.focus and win32gui.GetClassName(bound).lower().startswith(("edit","richedit")):
                return False
        if info.focus:
            name=win32gui.GetClassName(info.focus).lower()
            if name=="edit" or name.startswith("richedit"):
                if editor is not None and editor.CurrentNativeWindowHandle != info.focus:
                    return False
                if (win32gui.GetAncestor(info.focus,2)!=window or
                        win32process.GetWindowThreadProcessId(info.focus)[1]!=pid or
                        win32gui.GetWindowLong(info.focus,-16)&(0x800|0x20) or
                        win32gui.GetForegroundWindow()!=window):
                    return False
                # One undoable Unicode replacement. Rapid VK_PACKET sequences
                # can repeat the same character in RichEdit with Pinyin enabled.
                result=C.c_size_t()
                return bool(user32.SendMessageTimeoutW(W.HWND(info.focus),0xC2,1,
                    C.c_wchar_p(text),0x03,400,C.byref(result)))
        if editor is not None and (not info.focus or not editor.CurrentHasKeyboardFocus or editor.CurrentIsPassword):
            return False
        encoded = text.encode("utf-16-le")
        units = [int.from_bytes(encoded[i:i+2], "little") for i in range(0, len(encoded), 2)]
        keys = [(0, unit, flag) for unit in units for flag in (4, 6)]
    return send_keys(window, keys)


def send_keys(window, keys):
    if not window or window != win32gui.GetForegroundWindow():
        return False
    events = (Input * len(keys))(*(Input(1, Event(keyboard=Keyboard(*key, 0, 0))) for key in keys))
    return user32.SendInput(len(events), events, C.sizeof(Input)) == len(events)

