"""Exercise the installed Notepad, Chrome, or the open Codex composer without sending chat messages."""
import argparse
import ctypes
from pathlib import Path
import subprocess
import sys
import time
import uuid

import win32api as api
import win32con as k
import win32gui as gui
import win32process

from desktop_smoke import ROOT, CLASS, wait
from microsoft_pinyin.desktop import Desktop, send, uia, user32


from keyboard_state import lowercase_keyboard, scan_key


def run(mode, codex_pid, running=False, latency=False, capture=None, choose=None, keyboard="row", composition_check=False, writing=False, quality_rounds=0, probe_module=None):
    restored = None
    if mode == "codex":
        windows = []
        def visit(h, _):
            if (gui.IsWindowVisible(h) and gui.GetClassName(h) == "Chrome_WidgetWin_1"
                    and win32process.GetWindowThreadProcessId(h)[1] == codex_pid):
                windows.append(h)
        gui.EnumWindows(visit, None)
        if len(windows) != 1:
            raise ValueError("Expected one verified Codex desktop window")
        if gui.IsIconic(windows[0]):
            restored = windows[0]
    try:
        if restored:
            gui.ShowWindow(restored, k.SW_RESTORE)
            wait(lambda:not gui.IsIconic(restored), "restored Codex window")
            time.sleep(.4)
        return _exercise(mode, codex_pid, running, latency, capture, choose, keyboard,
                         composition_check, writing, quality_rounds, probe_module)
    finally:
        if restored and gui.IsWindow(restored):
            gui.ShowWindow(restored, k.SW_MINIMIZE)


@lowercase_keyboard()
def _exercise(mode, codex_pid, running, latency, capture, choose, keyboard, composition_check, writing, quality_rounds, probe_module):
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    folder = ROOT / ".cache"
    token = "IME-Microsoft-smoke-" + uuid.uuid4().hex[:12]
    target = None
    if mode in ("chrome", "edge"):
        target = folder / (token + ".html")
        target.write_text('<meta charset=utf-8><title>' + token +
                          '</title><textarea aria-label="ImeSmoke" autofocus rows=6 cols=40></textarea><input type=password aria-label="ImePassword">', "utf-8")
        browser = (r"C:\Program Files\Google\Chrome\Application\chrome.exe" if mode == "chrome"
                   else r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
        browser_flags=["--disable-gpu"] if getattr(getattr(probe_module,"args",None),"reliability",False) else []
        subprocess.Popen([browser,*browser_flags,
                          "--user-data-dir=" + str(folder / (("proof-options-"+token) if quality_rounds==-1 else ("smoke-"+mode))), "--no-first-run",
                          "--no-default-browser-check", "--disable-sync", "--disable-background-networking",
                          "--app=" + target.as_uri()])
    elif mode == "notepad":
        target = folder / (token + ".txt")
        target.write_text("", "utf-8")
        subprocess.Popen(["notepad.exe", str(target)])
    def find():
        hits = []
        def visit(h, _):
            if not gui.IsWindowVisible(h):
                return
            if mode == "codex":
                if win32process.GetWindowThreadProcessId(h)[1] == codex_pid and gui.GetClassName(h) == "Chrome_WidgetWin_1":
                    hits.append(h)
            elif token in gui.GetWindowText(h):
                hits.append(h)
        gui.EnumWindows(visit, None)
        return hits[0] if hits else None
    window = wait(find, "test window")
    pid = win32process.GetWindowThreadProcessId(window)[1]
    desk = Desktop(pid)
    if gui.GetForegroundWindow() != window:
        api.keybd_event(k.VK_MENU,0,0,0)
        api.keybd_event(k.VK_MENU,0,k.KEYEVENTF_KEYUP,0)
        try:
            gui.SetForegroundWindow(window)
        except gui.error:
            user32.SwitchToThisWindow(window,True)
        # The verified click below can activate an exposed blank editor even when
        # Windows declines a programmatic foreground request.
        if not (composition_check or quality_rounds):
            wait(lambda:gui.GetForegroundWindow()==window,"verified test window in foreground",4)
    root = desk.automation.ElementFromHandle(window)
    if mode == "notepad":
        rule = desk.automation.CreatePropertyCondition(uia.UIA_ClassNamePropertyId, "RichEditD2DPT")
    elif mode == "codex":
        rule = desk.automation.CreatePropertyCondition(uia.UIA_ControlTypePropertyId, 50004)
    else:
        rule = desk.automation.CreatePropertyCondition(uia.UIA_NamePropertyId, "ImeSmoke")
    def target_editor():
        nodes = root.FindAll(4,rule)
        for i in range(nodes.Length):
            node = nodes.GetElement(i)
            if not node.CurrentIsOffscreen and (mode != "codex" or "ProseMirror" in node.CurrentClassName.split()):
                return node
    field = wait(target_editor, "test editor")
    if composition_check or quality_rounds:
        # SetFocus alone can produce the legacy floating preedit at (0,0).
        # A real click activates the Chromium renderer's inline IME path.
        initial_value=field.GetCurrentPattern(uia.UIA_ValuePatternId).QueryInterface(uia.IUIAutomationValuePattern).CurrentValue
        assert initial_value.strip() in ("",field.CurrentName), "Existing draft, leave it alone"
        box=field.CurrentBoundingRectangle
        point=(int(box.left+18),int((box.top+box.bottom)/2))
        assert gui.GetAncestor(gui.WindowFromPoint(point),2)==window
        pos=gui.GetCursorPos()
        api.SetCursorPos(point)
        api.mouse_event(k.MOUSEEVENTF_LEFTDOWN,0,0,0,0)
        api.mouse_event(k.MOUSEEVENTF_LEFTUP,0,0,0,0)
        time.sleep(.12)
        api.SetCursorPos(pos)
        time.sleep(.15)
        field=wait(target_editor,"refreshed inline editor")
    else:
        field.SetFocus()
    def focused():
        return gui.GetForegroundWindow() == window and desk.automation.CompareElements(field, desk.automation.GetFocusedElement())
    if (composition_check or quality_rounds) and not focused() and gui.GetForegroundWindow()==window:
        # A blank ProseMirror may render padding as a separate surface.
        # We still click the measured insertion caret after seeding below.
        field.SetFocus()
    wait(focused, "focus on exact editor")
    def value():
        obj = field.GetCurrentPattern(uia.UIA_ValuePatternId)
        if obj:
            return obj.QueryInterface(uia.IUIAutomationValuePattern).CurrentValue.rstrip("\r\n")
        pat = field.GetCurrentPattern(uia.UIA_TextPatternId).QueryInterface(uia.IUIAutomationTextPattern)
        return pat.DocumentRange.GetText(256).rstrip("\r\n")
    initial = value()
    assert not initial or initial == field.CurrentName, "Existing draft, leave it alone"
    def key(v):
        assert focused(), "Focus changed"
        api.keybd_event(v, 0, 0, 0)
        api.keybd_event(v, 0, k.KEYEVENTF_KEYUP, 0)
        time.sleep(.05)
    def letters(s):
        for c in s:
            key(ord(c.upper()))
    def equal(s):
        return wait(lambda: value() == s, "editor content matched expected synthetic text")
    def clear(s):
        # Never select an entire conversation or an unverified draft.
        time.sleep(.12)
        assert focused() and value() == s and s
        text = field.GetCurrentPattern(uia.UIA_TextPatternId).QueryInterface(uia.IUIAutomationTextPattern)
        rng = text.DocumentRange
        assert rng.GetText(len(s)+2).rstrip("\r\n") == s
        setter=field.GetCurrentPattern(uia.UIA_ValuePatternId)
        if setter:
            try:
                setter.QueryInterface(uia.IUIAutomationValuePattern).SetValue("")
                wait(lambda: value() in ("",initial), "cleared exact synthetic value", 1)
                time.sleep(.35)
                return
            except (OSError, AssertionError):
                assert focused() and value()==s
        rng.Select()
        wait(lambda: focused() and text.GetSelection().GetElement(0).GetText(len(s)+2).rstrip("\r\n") == s, "synthetic selection")
        key(k.VK_BACK)
        wait(lambda: value() in ("",initial), "empty after test")
        time.sleep(.35)
    if quality_rounds==-1:
        if probe_module is None:
            import proof_options_desktop as probe_module
        proc,trace=probe_module.launch(pid,mode)
    else:
        proc = None if running else subprocess.Popen([sys.executable,"-m","microsoft_pinyin","--test-pid",str(pid)],cwd=ROOT)
    strip = None
    expected = set()
    result = {}
    try:
        strip = wait(lambda: gui.FindWindow(CLASS if running else CLASS+str(pid),None), "assistant window")
        def label(*kinds):
            return wait(lambda: gui.IsWindowVisible(strip) and (t:=gui.GetWindowText(strip)).partition(" ")[0] in kinds and t,
                        "visible " + "/".join(kinds))
        def accept():
            assert focused()
            scan_key(0x02)
        if quality_rounds==-1:
            return probe_module.probe_app(mode,window,strip,field,desk,focused,value,equal,clear,key,expected,initial,trace)
        if quality_rounds:
            from writing_smoke import mixed_quality
            return mixed_quality(window, strip, focused, value, equal, clear, key, expected, initial, quality_rounds)
        if writing:
            from writing_smoke import exercise
            return exercise(window,strip,desk,field,focused,value,equal,clear,key,expected)
        if composition_check:
            from microsoft_pinyin.ime_window import NativeCandidates
            native=NativeCandidates(desk.automation)
            left="我发现了一个小问题，有的时候我还在打字，AI的候选框就出来了，但这个候选框不是完整的，就是一个很小的框，"
            right="然后我希望重新调整按键。"
            phrase=left+right
            expected.add(phrase)
            time.sleep(.3)
            send(window,phrase)
            equal(phrase)
            for _ in right: key(k.VK_LEFT)
            # Establish the native caret by a mouse click at the actual
            # insertion point. A provider selection alone may be out of line.
            st=wait(desk.snapshot,"middle caret")
            x,y,_,line=st.rect
            location=(x+1,y+max(2,line//2))
            assert gui.GetAncestor(gui.WindowFromPoint(location),2)==window
            cursor=gui.GetCursorPos()
            api.SetCursorPos(location)
            api.mouse_event(k.MOUSEEVENTF_LEFTDOWN,0,0,0,0)
            api.mouse_event(k.MOUSEEVENTF_LEFTUP,0,0,0,0)
            time.sleep(.12)
            api.SetCursorPos(cursor)
            assert focused() and desk.snapshot().right.strip()==right
            time.sleep(.6)
            assert not gui.IsWindowVisible(strip),"caret movement opened the assistant"
            for sc in (0x13,0x16,0x14,0x16):  # physical R U T U
                assert focused()
                scan_key(sc)
                time.sleep(.15)
            try:
                wait(native.find,"Microsoft candidate menu")
                start=time.monotonic()
                seen=inline=overlap=0
                nearest=None
                saved=False
                while time.monotonic()-start<10:
                    h=native.find()
                    st=desk.snapshot()
                    if h and st:
                        seen+=1
                        x,y,w,line=st.rect
                        l,t,r,b=gui.GetWindowRect(h)
                        gap=max(0,l-x,x-r,t-y-line,y-b)
                        nearest=gap if nearest is None else min(nearest,gap)
                        near = gap<=max(line*2,40) and st.left.replace("'","").endswith("rutu")
                        inline+=int(near)
                        overlap+=int(gui.IsWindowVisible(strip))
                        if near and capture and not saved and time.monotonic()-start>2:
                            from PIL import ImageGrab
                            live_box=field.CurrentBoundingRectangle
                            crop_left=max(live_box.left,min(l,x-95))
                            crop_top=max(live_box.top-3,min(t,y)-3)
                            ImageGrab.grab((crop_left,crop_top,min(r,crop_left+550),b),all_screens=True).save(capture)
                            saved=True
                    time.sleep(.04)
                duration=time.monotonic()-start
                assert seen and inline>seen*.85,(seen,inline,nearest)
                assert not overlap,"assistant visible over native candidate"
                assert focused()
                scan_key(0x03)  # top-row 2 must reach Microsoft Pinyin
                wait(lambda:not native.find(),"Microsoft selection committed")
                result=value()
                assert result.startswith(left) and result.endswith(right)
                inserted=result[len(left):-len(right)]
                assert inserted and all("\u3400"<=c<="\u9fff" for c in inserted),inserted
                expected.add(result)
                # The model may rank punctuation first after a native commit.
                postcommit=label("AI","标点")
                clear(result)
                return {"native_seconds":round(duration,1),"native_samples":seen,"inline_samples":inline,
                        "nearest_gap_px":nearest,"assistant_overlap_samples":overlap,"native_second":inserted,
                        "after_commit":postcommit}
            finally:
                if focused() and native.find():
                    key(k.VK_ESCAPE)
        if latency:
            assert mode == "chrome"
            samples = []
            for phrase in ("这份实验报告还需要", "请把会议纪要发给", "我今天下午要去参加",
                           "请把文件保存到", "Good morning, how are ", "The capital of France is "):
                expected.add(phrase)
                assert focused()
                started = time.perf_counter()
                send(window, phrase)
                while time.perf_counter() - started < 2:
                    if gui.IsWindowVisible(strip):
                        break
                    time.sleep(.005)
                shown = bool(gui.IsWindowVisible(strip))
                samples.append({"prefix":phrase,"ms":round((time.perf_counter()-started)*1000) if shown else None,
                                "title":gui.GetWindowText(strip) if shown else ""})
                if shown and capture and phrase == "这份实验报告还需要":
                    from PIL import ImageGrab
                    time.sleep(.08)
                    l,t,r,b=gui.GetWindowRect(strip)
                    ImageGrab.grab((l-4,t-4,r+4,b+4),all_screens=True).save(capture)
                clear(phrase)
            return samples
        if choose is not None:
            # Verify the real registered chord and the exact selected string.
            phrase="这份实验报告还需要"
            expected.add(phrase)
            # Exercise an actual Pinyin commit, including the native menu
            # between the existing prefix and the last Chinese word.
            prefix = phrase[:-2]
            expected.add(prefix)
            send(window,prefix)
            equal(prefix)
            letters("xuyao")
            key(k.VK_SPACE)
            equal(phrase)
            title=label("AI")
            words=[item.split()[0] for item in title[3:].split(" | ")]
            if keyboard=="navigation":
                assert focused() and not (api.GetKeyState(k.VK_NUMLOCK)&1)
                scan_key(0x47)  # Num7 position emits Home with Num Lock off
                wait(lambda: (st:=desk.snapshot()) and not st.left and st.right.startswith(phrase),"keypad navigation")
                assert value()==phrase
                clear(phrase)
                return {"NumLock":"off","Num7":"Home","text_unchanged":True}
            if choose==0:
                assert focused() and api.GetKeyState(k.VK_NUMLOCK)&1
                key(k.VK_ESCAPE)
                wait(lambda: not gui.IsWindowVisible(strip), "Esc dismiss")
                time.sleep(.55)
                assert not gui.IsWindowVisible(strip) and value()==phrase
                send(window,"继续")
                expected.add(phrase+"继续")
                equal(phrase+"继续")
                label("AI")
                for number,sc in enumerate((0x52,0x4F,0x50,0x51,0x4B,0x4C,0x4D,0x47,0x48,0x49)):
                    assert focused()
                    scan_key(sc)
                    expected.add(phrase+"继续"+"0123456789"[:number+1])
                    equal(phrase+"继续"+"0123456789"[:number+1])
                    time.sleep(.30)
                clear(phrase+"继续0123456789")
                return {"Esc":"dismissed with unchanged text","next_edit":"shown","keypad":"0123456789"}
            assert len(words)>=choose,title
            expected.add(phrase+words[choose-1])
            assert focused()
            if keyboard=="ctrl":
                api.keybd_event(k.VK_CONTROL,0,0,0)
                time.sleep(.035)
                key(ord(str(choose)))
                api.keybd_event(k.VK_CONTROL,0,k.KEYEVENTF_KEYUP,0)
            else:
                scan_key(0x01+choose)  # physical number row, 1..9
            equal(phrase+words[choose-1])
            clear(phrase+words[choose-1])
            return {"choice":choose,"title":title,"committed":words[choose-1]}
        # A number chooses a native candidate. No Enter key is ever sent to Codex.
        letters("pyt")
        key(ord("2"))
        expected.add("PyTorch")
        equal("PyTorch")
        result["native"] = "pyt + 2 -> PyTorch"
        clear("PyTorch")
        if mode in ("chrome", "edge"):
            letters("nihao")
            key(k.VK_SPACE)
            expected.add("你好")
            equal("你好")
            letters("pyto")
            key(k.VK_RETURN)  # This is a local HTML textarea, never a chat.
            expected.add("你好pyto")
            equal("你好pyto")
            label("英文")
            accept()
            expected.add("你好PyTorch")
            equal("你好PyTorch")
            clear("你好PyTorch")
            result["mixed"] = "你好PyTorch"
        if mode == "codex":
            letters("nihao")
            key(k.VK_SPACE)
            expected.add("你好")
            equal("你好")
            letters("pyt")
            key(ord("2"))
            expected.add("你好PyTorch")
            equal("你好PyTorch")
            letters("ceshi")
            key(k.VK_SPACE)
            expected.add("你好PyTorch测试")
            equal("你好PyTorch测试")
            clear("你好PyTorch测试")
            result["mixed_native"] = "你好PyTorch测试"
            # Check auxiliary completion after literal English has been committed.
            send(window, "你好pyto")
            expected.add("你好pyto")
            equal("你好pyto")
            label("英文")
            accept()
            equal("你好PyTorch")
            clear("你好PyTorch")
            result["english_completion"] = "pyto -> PyTorch"
        chinese = "这份实验报告还需要"
        expected.add(chinese)
        assert focused()
        send(window,chinese)
        equal(chinese)
        if mode == "codex":
            snapshot = wait(desk.snapshot, "bounded composer context")
            assert snapshot.left == chinese and not snapshot.right.strip(), "Context escaped the composer"
            result["context"] = "exactly the draft before the caret"
        t = label("AI")
        candidate = t.split()[1]
        assert candidate and candidate != chinese
        expected.add(chinese+candidate)
        accept()
        equal(chinese+candidate)
        result["model"] = chinese+candidate
        clear(chinese+candidate)
        if mode in ("codex", "chrome", "edge"):
            # While the UIA selection is frozen, a new physical-style Pinyin key
            # must still invalidate the previous candidate.
            send(window,chinese)
            equal(chinese)
            label("AI")
            key(ord("N"))
            wait(lambda: not gui.IsWindowVisible(strip), "previous suggestion invalidated", 1)
            time.sleep(.7)
            assert not gui.IsWindowVisible(strip), "Old text was predicted again during composition"
            key(k.VK_ESCAPE)
            equal(chinese)
            clear(chinese)
            result["stale_preedit"] = "suppressed"
        result["restored_empty"] = value() in ("",initial)
        if mode in ("chrome", "edge"):
            password = root.FindFirst(4, desk.automation.CreatePropertyCondition(uia.UIA_NamePropertyId,"ImePassword"))
            password.SetFocus()
            wait(lambda: desk.automation.GetFocusedElement().CurrentIsPassword, "password focus")
            assert not desk.snapshot()
            wait(lambda: not gui.IsWindowVisible(strip), "no suggestions for password")
            result["password"] = "skipped"
        print(mode,result,flush=True)
        return result
    finally:
        if proc:
            if strip and gui.IsWindow(strip):
                gui.PostMessage(strip,k.WM_CLOSE,0,0)
            try: proc.wait(2)
            except subprocess.TimeoutExpired: proc.terminate()
        if focused() and value() in expected:
            clear(value())
        if mode in ("chrome", "edge") and token in gui.GetWindowText(window):
            gui.PostMessage(window,k.WM_CLOSE,0,0)
        if mode == "notepad" and focused() and value() in ("",initial) and token in gui.GetWindowText(window):
            for vk in (ord("S"),ord("W")):
                api.keybd_event(k.VK_CONTROL,0,0,0)
                key(vk)
                api.keybd_event(k.VK_CONTROL,0,k.KEYEVENTF_KEYUP,0)
                time.sleep(.25)


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("mode", choices=("chrome","edge","notepad","codex"))
    parser.add_argument("--codex-pid", type=int)
    parser.add_argument("--running", action="store_true", help="test the running tray companion")
    parser.add_argument("--quality-rounds", type=int, default=0)
    args=parser.parse_args()
    print(run(args.mode,args.codex_pid,args.running,quality_rounds=args.quality_rounds))

