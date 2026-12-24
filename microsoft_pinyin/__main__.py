"""Desktop companion entry point."""
import argparse
import ctypes
import os
from collections import deque
from dataclasses import replace
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException

import pywintypes
import win32api as api
import win32con as k
import win32event
import win32gui as gui
import win32process

from . import activity, preferences
from .editing import (confirmed_edit, inserted_at_caret, moved_inside_text, needs_insert_evidence,
                      settled_chromium_insert, note_input, input_matches)
from .backend import Backend
from .chromium_edits import ChromiumEdits, MAX_AGE
from .continuation import Suggestion, suggestions, manual_gap
from .proofread import Correction, IncompleteGeneration, preserves_quantities
from .proof_options import lookup, option_labels, probe
from .iterative_review import IterativeReview
from .recent_proof import RecentReview, automatic_passage, inserted_length
from .selection_tools import SelectionTools
from .desktop import Desktop, ManualTarget, SelectedText, executable_name, is_tray_surface, user32
from .engine import Engine
from .ime_window import NativeCandidates
from .mouse_shortcuts import MOUSE_ACTION, MouseShortcuts
from .manual_tools import ManualTools
from .panel import CandidatePanel, RowTimer, item_key
from .terms import DraftWindow, IDLE, TermBook, learn_batch

CLASS = "PersonalIME.MicrosoftPinyin.Companion"
TRAY = k.WM_APP + 1
DISMISS_ID = 30
CORRECT_ID = 31
UNDO_ID = 34
REQUEST_ID = 35


class UndoCorrection(Correction):
    """An inverse edit to a verified automatic correction."""


def content(state):
    if state:
        return state.window, state.control, state.left, state.right, state.composing, state.tail_distance, state.head_distance
    return None


def needs_further(review, rows, vocabulary):
    if not review.expand:
        return False
    if rows or review.buffered:
        return True
    # An empty first pass on a long, clean passage should not by itself trigger
    # another model job. Look for an actual dictionary or spelling candidate.
    if lookup(review.draft,review.left[:-len(review.draft)][-96:],review.right[:64],review.observed):
        return True
    return any(word.casefold() not in vocabulary for word in re.findall(r"[A-Za-z]{3,}",review.draft))


def initial_review(review, vocabulary, cancel):
    rows = review.initial(cancel)
    review.expand = needs_further(review, rows, vocabulary)
    return rows


def composition_sample(state):
    if not state: return None
    prefix,spelling=state.left,state.composing
    if not spelling and state.chromium:
        # Chromium sometimes exposes inline preedit in the editor's text range.
        match=re.search(r"(?<![a-zA-Z'])[a-zA-Z][a-zA-Z'’]{0,63}$",prefix)
        if not match: return None
        prefix,spelling=prefix[:match.start()],match.group()
    if not re.fullmatch(r"[a-zA-ZüÜ][a-zA-ZüÜ'’ ]{0,63}",spelling): return None
    return state.window,state.control,prefix,state.right,state.tail_distance,spelling


def committed_reading(sample,state):
    if not sample or not state: return None
    window,control,prefix,right,distance,spelling=sample
    if (distance is None or (window,control,right,distance)!=(state.window,state.control,state.right,state.tail_distance)
            or not state.left.startswith(prefix)):
        return None
    added=state.left[len(prefix):]
    if re.fullmatch(r"[\u3400-\u9fff]{1,32}",added): return added,spelling
    return None


class Companion:
    def __init__(self, only_pid=None):
        self.input_signal = None
        self.explicit_request = False
        self.caret_only = False
        self.diagnostics = deque(maxlen=48)
        self.job_started = self.scheduled_at = 0
        self.writeback = None
        self.undo = None
        self.app_identity = None
        self.disabled_here = set()
        warnings = []
        self.settings = preferences.load(warnings)
        self.persist = only_pid is None
        path=preferences.PREFS.with_name("microsoft-pinyin-terms.json") if self.persist else None
        self.terms=TermBook(path)
        self.drafts=DraftWindow(self.settings["term_window"])
        self.learned_version=-1
        self.term_window=None
        self.desktop = Desktop(only_pid)
        self.edit_events = ChromiumEdits(only_pid)
        self.await_insert_until = 0
        self.engine = Engine()
        self.diagnostics.extend(("启动", reason, 0) for reason in warnings + self.engine.warnings)
        self.native = NativeCandidates(self.desktop.automation)
        self.native_open = False
        self.native_number = None
        self.recent_preedit = None
        self.preedit_until = 0
        self.preedit = self.reading = None
        self.pool = ThreadPoolExecutor(max_workers=2)
        self.loading = self.backend = self.settings_window = None
        self.cancel_load = threading.Event()
        self.cancel_prediction = threading.Event()
        self.future = self.last = self.visible = self.pending = None
        self.unsettled_insert = None
        self.generation = 0
        self.review = None
        self.proof_notice = None
        self.raw_rows = []
        self.prediction_timer = RowTimer()
        self.proof_timer = RowTimer()
        self.pressed_item = None
        self.expand_at = 0
        self.added = 1
        self.handled = True
        self.running = True
        self.bindings = {}
        self.request_chord = self.request_attempt = None
        self.layout_dirty = False
        self.status = "就绪"
        self.due = self.fast_until = self.check_at = 0
        self.job_kind = "continue"
        self.selection = SelectionTools(self)
        self.manual = ManualTools(self)
        self.last_manual_target = None
        self.taskbar = gui.RegisterWindowMessage("TaskbarCreated")
        wc = gui.WNDCLASS()
        wc.hInstance = api.GetModuleHandle(None)
        wc.lpszClassName = CLASS + (str(only_pid) if only_pid else "")
        wc.lpfnWndProc = self.message
        wc.hCursor = gui.LoadCursor(0, k.IDC_HAND)
        gui.RegisterClass(wc)
        self.window = gui.CreateWindowEx(0x08000000 | k.WS_EX_TOOLWINDOW | k.WS_EX_TOPMOST,
            wc.lpszClassName, "微软拼音助手", k.WS_POPUP, 0,0,1,1,0,0,wc.hInstance,None)
        self.panel = CandidatePanel(self.window,self.settings)
        self.mouse_shortcuts=MouseShortcuts(self.window)
        self.activity_guard = activity.register(self.window)
        if self.activity_guard and self.settings["enabled"]:
            self.edit_events.start()
        self.icon = gui.LoadIcon(0, k.IDI_INFORMATION)
        self.tray(gui.NIM_ADD)
        if self.settings["enabled"]:
            self.configure(self.settings)

    def record(self, stage, reason, started):
        elapsed = max(0, round((time.monotonic() - started) * 1000))
        self.diagnostics.append((stage, reason, elapsed))

    def tray(self, action):
        tip = "微软拼音助手 · " + (self.status if self.settings["enabled"] else "辅助候选已关闭")
        gui.Shell_NotifyIcon(action,(self.window,1,gui.NIF_ICON|gui.NIF_MESSAGE|gui.NIF_TIP,TRAY,self.icon,tip[:63]))

    def reset(self, keep_events=False):
        if not keep_events:
            self.edit_events.clear()
        self.await_insert_until = 0
        self.unsettled_insert = None
        self.caret_only = False
        self.explicit_request = False
        self.check_at = 0
        self.expand_at = 0
        self.review = None
        self.proof_notice = None
        self.raw_rows = []
        self.prediction_timer = RowTimer()
        self.proof_timer = RowTimer()
        if self.future and self.job == self.generation and self.job_kind in ("proof", "further"):
            self.record("首轮" if self.job_kind == "proof" else "补查", "编辑已取消", self.job_started)
        self.writeback = None
        self.clear_undo()
        self.cancel_prediction.set()
        if self.future and not self.future.done() and self.backend:
            self.backend.interrupt(self.cancel_prediction)
        self.generation += 1
        self.pending = None
        self.handled = True
        self.hide()

    def toggle(self):
        self.manual.close()
        self.input_signal=None
        self.last_manual_target = None
        self.native_number = None
        self.recent_preedit = None
        self.bind_request(False)
        self.selection.stop()
        self.drafts=DraftWindow(self.settings["term_window"])
        self.learned_version=-1
        self.preedit = self.reading = None
        self.reset()
        self.last = None
        self.settings["enabled"] = not self.settings["enabled"]
        if self.activity_guard and self.settings["enabled"]:
            self.edit_events.start()
        else:
            self.edit_events.close()
        if self.persist: preferences.save(self.settings)
        if self.settings["enabled"] and not self.backend and not self.loading:
            self.configure(self.settings)
        self.tray(gui.NIM_MODIFY)

    def update_app(self, state):
        if not any(self.settings.get(key) for key in preferences.APP_LISTS):
            self.disabled_here.clear()
            self.app_identity = None
            return
        window = state.window if state else None
        try:
            pid = win32process.GetWindowThreadProcessId(window)[1] if window else None
        except pywintypes.error:
            pid = None
        identity = window, pid
        if self.app_identity == identity:
            return
        self.app_identity = identity
        try:
            name = executable_name(pid) if pid else ""
        except (pywintypes.error, OSError):
            name = ""
        self.disabled_here = {key for key in preferences.APP_LISTS if self.settings[key]
                              and (not name or name in self.settings[key])}
        if "no_learning_apps" in self.disabled_here:
            self.drafts.finish()

    def schedule(self, now, added=None, *, caret_only=False, explicit=False):
        self.explicit_request = explicit
        self.caret_only = caret_only
        if added is not None:
            self.added = added
        self.scheduled_at = now
        self.handled = "no_prediction_apps" in self.disabled_here or not any(self.settings["keys"]) or (
            not explicit and self.settings.get("prediction_auto_hide", False) and self.settings["prediction_hide_seconds"] == 0)
        self.due = now + self.settings["delay_ms"] / 1000
        check = (not caret_only and self.settings["proofread"] and "no_proof_apps" not in self.disabled_here
                 and not (not explicit and self.settings.get("proof_auto_hide") and self.settings["proof_hide_seconds"] == 0))
        self.check_at = now + self.settings["proof_delay_ms"] / 1000 if check else 0
        self.fast_until = now + .9

    def register_shortcut(self,action,mods,vk,owner):
        if vk in preferences.MOUSE_KEYS:
            self.mouse_shortcuts.bind(action,mods,vk,owner)
        else:
            gui.RegisterHotKey(self.window,action,mods|0x4000,vk)

    def unregister_shortcut(self,action):
        mouse=getattr(self,"mouse_shortcuts",None)
        if not mouse or not mouse.unbind(action):
            gui.UnregisterHotKey(self.window,action)

    def bind_request(self, state):
        key = self.settings.get("request_key") if state else ""
        attempt = (key,state.window) if key else None
        if attempt == getattr(self,"request_attempt",None):
            return
        if getattr(self,"request_chord",None):
            self.unregister_shortcut(REQUEST_ID)
        self.request_chord = None
        self.request_attempt = attempt
        if key:
            mods,vk = preferences.parse_key(key)
            try:
                self.register_shortcut(REQUEST_ID,mods,vk,state.window)
                self.request_chord = mods,vk
            except pywintypes.error:
                self.status = "唤起建议快捷键已被占用"
                self.tray(gui.NIM_MODIFY)

    def request_suggestions(self):
        state = self.desktop.snapshot(include_selection=True)
        if (not self.settings["enabled"] or (state and state.composing) or self.native.find()
                or self.writeback or self.selection.verification):
            return
        if not state:
            target = self.desktop.manual_target()
            if target and self.request_attempt == (self.settings["request_key"], target.window) and self.request_chord:
                self.start_manual(target, self.request_chord)
            return
        self.update_app(state)
        if isinstance(state,SelectedText):
            self.selection.observe(state)
            if self.selection.phase!="working":
                self.selection.click("检查错字")
            return
        if not state.left.strip() or (state.chromium or state.word_body) and not self.activity_guard:
            return
        self.selection.stop()
        self.reset()
        self.last = state
        now = time.monotonic()
        self.schedule(now,len(state.left),explicit=True)
        self.due = now
        if self.check_at:
            self.check_at = now

    def observe_key(self, vk, released):
        if (vk==k.VK_BACK and not released and self.settings["learn_terms"]
                and "no_learning_apps" not in self.disabled_here and not self.native_open):
            self.drafts.backspace(self.last)
        if released:
            if self.native_number and vk==self.native_number[1]:
                self.native_number = (*self.native_number[:3],api.GetLastInputInfo())
            return
        self.native_number = None
        if vk not in (k.VK_CONTROL,k.VK_SHIFT,k.VK_MENU):
            self.input_signal=note_input(getattr(self,"input_signal",None),self.last,time.monotonic(),vk,
                api.GetAsyncKeyState(k.VK_CONTROL)&0x8000,api.GetAsyncKeyState(k.VK_SHIFT)&0x8000,
                api.GetAsyncKeyState(k.VK_MENU)&0x8000)
        if self.native_open and (0x41<=vk<=0x5a or vk==0xde):
            return  # More spelling at the same open composition; keep its caret anchor.
        recent,self.recent_preedit = self.recent_preedit,None
        now=time.monotonic()
        if (0x31<=vk<=0x39 and recent and now<recent[1] and self.last
                and (self.last.window,self.last.control)==(recent[0].window,recent[0].control)):
            self.native_number = (recent[0],vk,now+.65,api.GetLastInputInfo())

    def finish_settings(self, requested):
        self.manual.close()
        self.selection.stop()
        self.reset()
        if self.settings.get("no_learning_apps") != requested.get("no_learning_apps"):
            self.drafts = DraftWindow(self.settings["term_window"])
            self.learned_version = -1
        self.app_identity = None
        previous=self.settings
        self.settings = dict(requested,enabled=self.settings["enabled"],learn_terms=self.settings["learn_terms"],
                             term_window=self.settings["term_window"])
        self.update_app(self.last)
        self.panel.settings = self.settings
        if self.persist and previous!=self.settings:
            preferences.save(self.settings)
        self.status = self.model_status()
        if self.settings_window:
            self.settings_window.profile=self.backend.proof_profile if self.backend else {}
            self.settings_window.profile_model=str(self.backend.model) if self.backend else ""
            self.settings_window.finished(self.status,applied=True)
        self.tray(gui.NIM_MODIFY)

    def model_status(self):
        if not self.backend: return self.status
        features=("支持逐轮和传统校对" if self.backend.proof_score else "可用文本复核，跳过词元评分") if self.backend.proof_chat else "结构化输出不可用，校对已停用"
        profile=None if self.settings.get("iterative_proof") else self.backend.proof_profile.get(self.settings["proof_strategy"])
        if self.settings.get("iterative_proof"):
            evidence="自动逐轮纠错 · 每轮一处，最多三轮"
        elif profile:
            sample="历史离线样例" if profile.get("historical") else "离线样例"
            evidence=f"{sample}前三命中 {profile['hit']}/{profile['n']}，正确句提示 {profile['false']}/{profile['clean']}"
        else:
            evidence="该模型尚无本版质量评测"
        cancellation="" if self.backend.proof_cancel else " · 未确认请求中断，旧结果会丢弃"
        cache = f"提示缓存 {self.backend.prompt_cache_mb} MB" if self.backend.prompt_cache_mb else "提示缓存已关闭"
        return f"{self.backend.model.stem} · {self.backend.device} · {cache} · {features} · {evidence}{cancellation}"

    def start_backend(self, requested):
        backend=Backend(requested["model"],requested["device"],
                        prompt_cache_mb=requested["prompt_cache_mb"]).start(self.cancel_load)
        try:
            probe(backend,self.cancel_load)
            from .proof_profile import cancellable, measured
            backend.proof_cancel=cancellable(backend)
            backend.proof_profile=measured(backend.model)
            return backend
        except BaseException:
            backend.close()
            raise

    def configure(self, requested):
        if self.loading:
            if self.settings_window: self.settings_window.finished("模型正在加载，请稍后应用")
            return
        if (self.backend and self.backend.process and self.backend.process.poll() is None
                and (str(self.backend.model),self.backend.device,self.backend.prompt_cache_mb)
                == (requested["model"],requested["device"],requested["prompt_cache_mb"])):
            self.finish_settings(requested)
            return
        self.status = "正在加载 " + requested["device"] + " 模型"
        self.tray(gui.NIM_MODIFY)
        try:
            with open(requested["model"],"rb") as stream:
                if stream.read(4)!=b"GGUF": raise ValueError("无效的 GGUF 文件")
        except (OSError,ValueError) as error:
            self.status=str(error)
            if self.settings_window and all(requested[k]==self.settings[k] for k in ("model","device","prompt_cache_mb")):
                self.status="已保存其他设置，模型未加载 · "+str(error)
                self.finish_settings(requested)
                return
            if self.settings_window: self.settings_window.finished(self.status)
            self.tray(gui.NIM_MODIFY)
            return
        self.manual.close()
        self.selection.stop()
        self.reset()
        self.last=None
        self.restore_model = dict(self.settings) if self.backend and self.backend.process and self.backend.process.poll() is None else None
        self.load_error=""
        if self.backend:
            self.backend.close()
            self.backend=None
        self.loading=self.pool.submit(self.start_backend,requested),dict(requested)

    def check_loading(self):
        if not self.loading or not self.loading[0].done():
            return
        task, requested = self.loading
        self.loading = None
        try:
            new = task.result()
        except Exception as error:
            if self.restore_model and not self.cancel_load.is_set():
                previous,self.restore_model=self.restore_model,None
                self.load_error=f"切换失败，已恢复原模型 · {str(error)[:80]}"
                self.loading=self.pool.submit(self.start_backend,previous),previous
                return
            self.status = str(error)[:120]
            if self.settings_window: self.settings_window.finished(self.status)
            self.tray(gui.NIM_MODIFY)
            return
        old, self.backend = self.backend, new
        waiting = not self.handled or bool(self.check_at)
        caret_only, explicit = self.caret_only,self.explicit_request
        self.finish_settings(requested)
        if waiting: self.schedule(time.monotonic(), caret_only=caret_only,explicit=explicit)
        if old: old.close()
        if self.load_error:
            self.status=self.load_error
            if self.settings_window: self.settings_window.finished(self.status)
            self.tray(gui.NIM_MODIFY)

    def open_settings(self):
        from .settings_ui import SettingsWindow
        if self.settings_window:
            dialog = self.settings_window.download_dialog
            if dialog and dialog.window.winfo_exists():
                self.settings_window.root.deiconify()
                dialog.window.lift()
                return
            if self.settings_window.root.state()!="withdrawn":
                self.settings_window.root.deiconify()
                self.settings_window.root.lift()
                return
            self.settings_window.root.destroy()
        self.settings_window = SettingsWindow(self.settings,self.configure,self.model_status(),
                                            self.backend.proof_profile if self.backend else {})

    def set_learning(self,enabled,limit):
        self.reset()
        if not enabled:
            self.drafts=DraftWindow(limit)
        self.drafts.limit=limit
        self.drafts.history=self.drafts.history[-limit:]
        self.learned_version=-1
        self.input_signal=None
        self.settings.update(learn_terms=enabled,term_window=limit)
        if self.persist: preferences.save(self.settings)

    def open_terms(self):
        from .term_window import TermWindow
        if self.term_window:
            self.term_window.refresh()
            self.term_window.root.deiconify()
            self.term_window.root.lift()
        else: self.term_window=TermWindow(self)

    def start_manual(self, target, chord=None):
        self.bind_request(None)
        self.selection.stop()
        self.reset()
        self.last = None
        self.update_app(target)
        if target:
            self.manual.request(target, chord)
        else:
            self.manual.open("", set(self.disabled_here))

    def tray_manual(self, target):
        if self.manual.root:
            self.manual.root.deiconify()
            self.manual.root.lift()
            self.manual.source.focus_force()
            return
        if target:
            try:
                foreground = gui.GetForegroundWindow()
                if ((foreground in (self.window, target.window) or is_tray_surface(foreground))
                        and gui.IsWindow(target.window) and not gui.IsIconic(target.window)
                        and win32process.GetWindowThreadProcessId(target.window)[1] == target.pid):
                    gui.SetForegroundWindow(target.window)
                    if self.desktop.manual_target() == target:
                        self.start_manual(target)
                        return
            except pywintypes.error:
                pass
        self.start_manual(None)

    def menu(self):
        target = (self.last_manual_target if is_tray_surface(gui.GetForegroundWindow())
                  else self.desktop.manual_target())
        menu = gui.CreatePopupMenu()
        try:
            gui.AppendMenu(menu,k.MF_STRING|(k.MF_CHECKED if self.settings["enabled"] else 0),1,"显示辅助候选")
            gui.AppendMenu(menu,k.MF_STRING,7,"打开手动工具…")
            gui.AppendMenu(menu,k.MF_STRING,4,"模型与快捷键设置…")
            gui.AppendMenu(menu,k.MF_STRING,5,"个人术语与自动学习…")
            gui.AppendMenu(menu,k.MF_STRING,3,"管理微软拼音原生短语")
            gui.AppendMenu(menu,k.MF_STRING,6,"最近运行诊断…")
            gui.AppendMenu(menu,k.MF_DISABLED,0,self.status)
            gui.AppendMenu(menu,k.MF_STRING,2,"退出助手")
            x,y = gui.GetCursorPos()
            gui.SetForegroundWindow(self.window)
            result=gui.TrackPopupMenu(menu,k.TPM_RETURNCMD|k.TPM_RIGHTBUTTON,x,y,0,self.window,None)
            if result == 1: self.toggle()
            elif result == 2: self.running = False
            elif result == 3: os.startfile("ms-settings:regionlanguage-chsime-pinyin-udp")
            elif result == 4: self.open_settings()
            elif result == 5: self.open_terms()
            elif result == 7: self.tray_manual(target)
            elif result == 6:
                lines = [f"{stage} · {reason} · {ms} 毫秒" for stage,reason,ms in list(self.diagnostics)[-16:]]
                gui.MessageBox(self.window, "\n".join(lines) or "暂无记录", "最近运行诊断（从旧到新）", k.MB_OK)
        finally:
            gui.DestroyMenu(menu)

    def message(self,h,msg,w,l):
        if msg == MOUSE_ACTION:
            if self.mouse_shortcuts.is_current(w,l):
                return self.message(h,k.WM_HOTKEY,w,0)
            return 0
        if msg == self.taskbar and hasattr(self,"icon"):
            self.tray(gui.NIM_ADD)
        elif msg in (0x02E0,k.WM_DISPLAYCHANGE,k.WM_SETTINGCHANGE):
            # Defer layout until tick has verified the current editor and caret.
            self.layout_dirty = True
            return gui.DefWindowProc(h,msg,w,l)
        elif msg == 0x00FF:
            self.fast_until = time.monotonic() + .8
            if self.settings["enabled"] and self.last and self.last.window == gui.GetForegroundWindow():
                allowed = list(self.bindings.values())
                if self.request_chord:
                    allowed.append(self.request_chord)
                if self.undo:
                    allowed.append(self.undo[2])
                if self.pending and self.pending[2]:
                    allowed.append(self.pending[2])
                enter=self.drafts.enter if self.settings["learn_terms"] and "no_learning_apps" not in self.disabled_here and not self.native_open else None
                if activity.invalidates(l,allowed,enter,self.observe_key):
                    # UIA may publish an insertion before its last raw key
                    # notification is dequeued. Preserve an already observed
                    # insertion across that debounce interval, subject to the
                    # native composition gate on every subsequent tick.
                    waiting = self.review is None and (not self.handled or bool(self.check_at))
                    waiting = waiting or (self.future and self.job_kind=="proof" and self.job == self.generation)
                    caret_only = self.caret_only
                    append_observation=self.unsettled_insert
                    self.reset()
                    if not self.native_open:
                        self.unsettled_insert=append_observation
                    if waiting and not self.native_open:
                        self.schedule(time.monotonic(), caret_only=caret_only)
            return gui.DefWindowProc(h,msg,w,l)
        elif msg == k.WM_APP + 2: self.open_settings()
        elif msg == TRAY and l in (k.WM_LBUTTONUP,k.WM_RBUTTONUP): self.menu()
        elif msg == k.WM_MOUSEACTIVATE: return 3
        elif msg == k.WM_LBUTTONDOWN:
            idx = self.panel.hit(l & 0xffff,(l>>16) & 0xffff)
            self.pressed_item = None
            if self.visible and 0 <= idx < len(self.visible[1]):
                self.pressed_item = item_key(self.visible[1][idx])
                gui.SetCapture(h)
        elif msg in (k.WM_CAPTURECHANGED,k.WM_CANCELMODE):
            self.pressed_item = None
            return gui.DefWindowProc(h,msg,w,l)
        elif msg == k.WM_HOTKEY and w == REQUEST_ID:
            if self.request_chord:
                self.request_suggestions()
        elif msg == k.WM_HOTKEY and w == UNDO_ID:
            if self.undo:
                state, inverse, chord = self.undo
                self.reset()
                self.pending = ((state, inverse),time.monotonic()+1,chord)
        elif msg == k.WM_HOTKEY and w==DISMISS_ID:
            if self.selection.target: self.selection.dismiss()
            elif self.visible: self.reset()
        elif msg in (k.WM_LBUTTONUP,k.WM_HOTKEY):
            idx = self.panel.hit(l & 0xffff,(l>>16) & 0xffff) if msg == k.WM_LBUTTONUP else (w-1)%9
            if msg == k.WM_LBUTTONUP:
                pressed, self.pressed_item = self.pressed_item, None
                if user32.GetCapture() == h:
                    gui.ReleaseCapture()
                if not self.visible or not 0 <= idx < len(self.visible[1]) or pressed != item_key(self.visible[1][idx]):
                    return 0
            if self.visible and msg==k.WM_HOTKEY and CORRECT_ID<=w<CORRECT_ID+3:
                positions=[i for i,row in enumerate(self.visible[1]) if isinstance(row,Correction)]
                index=w-CORRECT_ID
                idx=positions[index] if index<len(positions) else -1
            if self.visible and 0 <= idx < len(self.visible[1]) and (msg != k.WM_HOTKEY or w in self.bindings):
                state,rows = self.visible
                if isinstance(state,SelectedText):
                    if msg==k.WM_LBUTTONUP:
                        self.selection.click(rows[idx].insert)
                    return 0
                binding = self.bindings.get(w) if msg==k.WM_HOTKEY else None
                self.reset()
                self.pending = ((state,rows[idx]),time.monotonic()+1,binding)
        elif msg == k.WM_MOUSEMOVE and self.visible:
            hover = self.panel.hit(l & 0xffff,(l>>16) & 0xffff)
            if hover != self.panel.hover:
                self.panel.hover=hover
                gui.InvalidateRect(h,None,False)
        elif msg == k.WM_PAINT and hasattr(self,"panel"):
            self.panel.paint()
        elif msg == k.WM_ERASEBKGND: return 1
        elif msg == k.WM_CLOSE: self.running=False
        else: return gui.DefWindowProc(h,msg,w,l)
        return 0

    def clear_bindings(self):
        for key in self.bindings: self.unregister_shortcut(key)
        self.bindings.clear()

    def hide(self):
        self.pressed_item = None
        if user32.GetCapture() == self.window: gui.ReleaseCapture()
        if self.visible: gui.ShowWindow(self.window,k.SW_HIDE)
        self.clear_bindings()
        self.visible = None
        self.panel.placement = None
        self.panel.slots.clear()

    def show_actions(self,state,choices,preview,page):
        self.hide()
        if gui.GetForegroundWindow()!=state.window or self.native.find(): return
        rows=[Suggestion(text,text,"选区") for hint,text in choices]
        self.labels=[hint for hint,text in choices]
        self.visible=(state,rows)
        self.panel.hover=-1
        try:
            mods,vk=preferences.parse_key(self.settings["dismiss"])
            self.register_shortcut(DISMISS_ID,mods,vk,state.window)
            self.bindings[DISMISS_ID]=(mods,vk)
        except pywintypes.error:
            pass
        self.panel.layout(state,rows,self.labels,False,preview,page)
        visible_rows=rows[:len(self.panel.cells)]
        self.visible=(state,visible_rows)
        gui.SetWindowText(self.window,"选区 "+" | ".join(r.label for r in visible_rows)+(("\n"+preview) if preview else ""))

    def show(self,state,rows):
        if (state.composing or state.rect[3] < 1
                or gui.GetForegroundWindow() != state.window or self.native.find()):
            self.reset()
            return
        # Keep the complete model output until the edit changes. An expired
        # correction still counts as a result when the follow-up pass finishes.
        self.raw_rows = rows
        chords = self.settings["keys"]
        words = [r for r in rows if not isinstance(r,Correction)]
        word_keys = tuple(item_key(r) for r,chord in zip(words,chords) if chord)
        proof_keys = tuple(item_key(r) for r in rows if isinstance(r,Correction))
        if self.proof_notice:
            proof_keys += (self.proof_notice,)
        now = time.monotonic()
        def duration(group):
            if self.settings[group+"_auto_hide"]:
                seconds=self.settings[group+"_hide_seconds"]
                if seconds or not getattr(self,"explicit_request",False):
                    return seconds
            return None
        self.prediction_timer.update(word_keys,duration("prediction"),now)
        self.proof_timer.update(proof_keys,duration("proof"),now)
        # Update an open popup in place so a held button keeps its original owner.
        self.clear_bindings()
        self.labels = []
        visible_rows = []
        correction_keys=[self.settings["correct_key"],*self.settings["other_correct_keys"]]
        correction_count=0
        slot = 0
        for row in rows:
            if isinstance(row,Correction):
                if self.proof_timer.expired:
                    continue
                visible_rows.append(row)
                chord=correction_keys[correction_count]
                key_id=CORRECT_ID+correction_count
                correction_count+=1
                if not chord:
                    self.labels.append("点击")
                    continue
                mods,vk=preferences.parse_key(chord)
                try:
                    self.register_shortcut(key_id,mods,vk,state.window)
                    self.bindings[key_id]=(mods,vk)
                    self.labels.append(chord)
                except pywintypes.error:
                    self.labels.append("点击")
                continue
            slot += 1
            chord = chords[slot-1]
            if not chord or self.prediction_timer.expired:
                continue
            visible_rows.append(row)
            # Hotkey IDs index displayed rows; their actual keys keep the original slot.
            idx = len(visible_rows)
            mods,vk = preferences.parse_key(chord)
            try:
                self.register_shortcut(idx,mods,vk,state.window)
                self.bindings[idx]=(mods,vk)
                label=chord
            except pywintypes.error:
                label="点击"
            if self.settings["top_row"]:
                digit = ord("0")+slot
                try:
                    gui.RegisterHotKey(self.window,idx+9,0x4000,digit)
                    self.bindings[idx+9]=(0,digit)
                    label=str(slot)
                except pywintypes.error:
                    pass
            self.labels.append(label)
        if not visible_rows and (not self.proof_notice or self.proof_timer.expired):
            self.hide()
            return
        rows = visible_rows
        mods,vk = preferences.parse_key(self.settings["dismiss"])
        try:
            self.register_shortcut(DISMISS_ID,mods,vk,state.window)
            self.bindings[DISMISS_ID] = (mods,vk)
        except pywintypes.error:
            self.status = f"收起候选的 {self.settings['dismiss']} 已被占用"
            self.tray(gui.NIM_MODIFY)
        self.visible = state, rows
        self.panel.hover = -1
        self.render_candidates(state)

    def render_candidates(self,state):
        rows = self.visible[1]
        notice = self.proof_notice if self.proof_notice and not self.proof_timer.expired else ""
        caption = [r.label+"  "+label for r,label in zip(rows,self.labels)]
        if notice: caption.append(notice)
        gui.SetWindowText(self.window,(rows[0].kind+" " if rows else "")+" | ".join(caption))
        self.panel.layout(state,rows,self.labels,self.settings["probabilities"],notice=notice)
        cursor = gui.GetCursorPos()
        self.panel.hover = self.panel.hit(*gui.ScreenToClient(self.window,cursor)) if gui.WindowFromPoint(cursor)==self.window else -1

    def show_proof_notice(self,state,text):
        if text == "本次没有修改建议" and any(isinstance(r,Correction) for r in self.raw_rows):
            return
        self.proof_notice = text
        self.show(state,self.raw_rows)

    def show_corrections(self,state,rows):
        previous=self.raw_rows
        across=self.settings["protect_term_across_caret"]
        edits=[r for r in rows if not self.terms.protects(state.left,r,state.right,across)]
        if edits:
            # A short first pass may have seen only one occurrence of a repeated word.
            draft = automatic_passage(state.left, state.right)
            edits = option_labels(draft, [replace(r,label=f"纠错  {r.prefix} → {r.insert}") for r in edits])
            if edits == [r for r in previous if isinstance(r,Correction)]:
                return
            self.proof_notice = None
            self.show(state,[*(r for r in previous if not isinstance(r,Correction)),*edits])
    
    def show_predictions(self,state,rows):
        correction = [r for r in self.raw_rows if isinstance(r,Correction)]
        self.show(state,[*rows,*correction])

    def clear_undo(self):
        if self.undo:
            self.unregister_shortcut(UNDO_ID)
            self.undo = None

    def remember_undo(self, state, edit):
        chord = self.settings.get("undo_key")
        if not chord or state.tail_distance is None:
            return
        binding = preferences.parse_key(chord)
        try:
            self.register_shortcut(UNDO_ID,*binding,state.window)
        except pywintypes.error:
            self.status = "撤销纠错快捷键已被占用"
            self.tray(gui.NIM_MODIFY)
            return
        inverse = UndoCorrection("撤销纠错", edit.prefix, "纠错", prefix=edit.insert, trailing=edit.trailing)
        self.undo = state, inverse, binding

    def accept(self,current,now):
        (old,result),end,binding = self.pending
        if (now>=end or content(current)!=content(old) or current.composing
                or current.head_distance is None or current.tail_distance is None):
            self.pending=None
            return
        keys = [k.VK_MENU,k.VK_CONTROL,k.VK_SHIFT,k.VK_LWIN,k.VK_RWIN]
        if binding: keys.append(binding[1])
        if any(api.GetAsyncKeyState(key)&0x8000 for key in keys): return
        if isinstance(result,Correction):
            across=self.settings["protect_term_across_caret"]
            if not isinstance(result, UndoCorrection) and self.terms.protects(current.left,result,current.right,across):
                self.pending = None
                return
        trailing = result.trailing if isinstance(result, Correction) else ""
        prefix = result.prefix + trailing
        expected = (current.left[:len(current.left)-len(prefix)] + result.insert + trailing)[-256:]
        started = time.monotonic()
        if isinstance(result,Correction) and not preserves_quantities(
                current.left+current.right,current.left[:-len(prefix)]+result.insert+trailing+current.right):
            self.pending=None
            return
        # The physical key accepted an assistant choice. It cannot also
        # establish authorship of the text about to be dispatched.
        self.input_signal=None
        if result.prefix:
            self.desktop.replace_prefix(current, result.prefix, result.insert, trailing)
        else:
            self.desktop.insert(current, result.insert)
        self.pending = None
        self.handled = True
        self.writeback = (current, expected, started, result)
        self.check_writeback(self.desktop.snapshot(), time.monotonic())

    def check_writeback(self, state, now):
        original, expected, started, edit = self.writeback
        same = state and (state.window,state.control) == (original.window,original.control)
        caret = same and not isinstance(state, SelectedText) and not state.composing
        if caret and confirmed_edit(original,state,expected,edit):
            self.input_signal=None
            self.writeback = None
            undoing = isinstance(edit, UndoCorrection)
            self.record("撤销" if undoing else "写回", "已读回修改", started)
            if isinstance(edit, Correction):
                if not undoing:
                    self.remember_undo(state, edit)
                self.last = state
                self.schedule(now)
                self.check_at = 0
            return
        if (state is None or same) and now < started + .65:
            return  # Chromium may publish the new text and caret in separate frames.
        self.writeback = None
        unchanged = caret and content(state) == content(original)
        notice = "编辑器未采用此项" if unchanged else "未能确认写回，请核对正文"
        self.record("写回", "原文未变" if unchanged else "未能确认", started)
        self.status = notice
        self.tray(gui.NIM_MODIFY)
        if unchanged:
            self.show_proof_notice(state, notice)

    def tick(self):
        self.check_loading()
        manual = getattr(self, "manual", None)
        if manual and manual.pending:
            manual.capture()
            return
        if manual and manual.root:
            if manual.active():
                manual.poll()
                return
            manual.close()
        if not self.settings["enabled"]: return
        state=self.desktop.snapshot(include_selection=True)
        request_target = state
        if manual:
            if state:
                try:
                    pid = win32process.GetWindowThreadProcessId(state.window)[1]
                    self.last_manual_target = ManualTarget(state.window, pid, state.control)
                except pywintypes.error:
                    self.last_manual_target = None
            else:
                request_target = self.desktop.manual_target()
                if not is_tray_surface(gui.GetForegroundWindow()):
                    self.last_manual_target = request_target
                if request_target and self.settings.get("request_key") and self.native.find():
                    request_target = None
        self.update_app(request_target)
        self.bind_request(request_target if request_target and not (state and state.composing) and not self.native_open else None)
        learning = self.settings["learn_terms"] and "no_learning_apps" not in self.disabled_here
        if self.selection.verification:
            self.selection.verify(state)
            return
        if self.writeback:
            self.check_writeback(state, time.monotonic())
            return
        refresh_layout,self.layout_dirty = self.layout_dirty,False
        if isinstance(state,SelectedText):
            self.input_signal=None
            self.native_number=None
            self.recent_preedit=None
            self.preedit = self.reading = None
            if self.drafts.owner and self.drafts.owner != (state.window, state.control):
                self.drafts.finish()
            if self.last is not None:
                self.reset()
                self.last=None
            if self.future and self.future.done():
                self.future=None  # superseded by a selection
            if self.native.find(): self.selection.stop()
            else:
                self.selection.observe(state)
                if refresh_layout and self.visible: self.selection.render()
            return
        if self.selection.target: self.selection.stop()
        if state and (state.chromium or state.word_body) and not self.activity_guard: state=None
        now=time.monotonic()
        recent=getattr(self,"recent_preedit",None)
        if recent and (now>=recent[1] or gui.GetForegroundWindow()!=recent[0].window or
                       (state and (state.window,state.control)!=(recent[0].window,recent[0].control))):
            self.recent_preedit=None
        # The shell candidate window is an independent signal. Chromium can
        # report an empty composition even with a visible Pinyin preedit.
        if (state or self.last) and ((state and state.composing) or self.native.find()):
            if not self.native_open:
                self.reset()
            else:
                self.edit_events.clear()
            self.native_open = True
            self.preedit = composition_sample(state)
            # Some native preedits are hosted outside the Chromium text range.
            # In that case retain the caret from just before the picker opened.
            anchor = replace(state,left=self.preedit[2]) if self.preedit else self.last
            if (anchor and anchor.chromium and anchor.right and anchor.head_distance is not None
                    and gui.GetForegroundWindow()==anchor.window
                    and (not state or (state.window,state.control)==(anchor.window,anchor.control))):
                self.recent_preedit = anchor,now+.25
            self.preedit_until = now + MAX_AGE
            self.reading = None
            return
        # Electron can close the native picker one frame before replacing its
        # inline spelling. Keep the pre-composition baseline for that conversion.
        # An explicitly committed literal spelling still proceeds at the deadline.
        if (self.native_open and self.preedit and state and state.chromium
                and now < self.preedit_until and composition_sample(state) == self.preedit):
            return
        if (self.native_open and state and state.word_body and self.last and now<self.preedit_until
                and (state.window,state.control)==(self.last.window,self.last.control)
                and state.left.startswith(self.last.left)
                and re.fullmatch("[A-Za-züÜ'’ ]+",state.left[len(self.last.left):])):
            return  # Word can publish the final conversion just after the native list closes.
        pending_number = getattr(self,"native_number",None)
        if pending_number:
            sample,_,deadline,stamp = pending_number
            def idle():
                return time.monotonic()<deadline and api.GetLastInputInfo()==stamp
            if (not idle() or gui.GetForegroundWindow()!=sample.window
                    or state and (state.window,state.control)!=(sample.window,sample.control)):
                self.native_number=None
            elif state and (outcome:=self.desktop.recover_native_caret(sample,state,idle)):
                self.native_number=None
                self.record("原生选词",outcome,now)
                return
        native_ended = self.native_open
        self.native_open = False
        sample,self.preedit=self.preedit,None
        if self.pending:
            self.accept(state,now)
            return
        old,self.last=self.last,state
        if self.unsettled_insert and now > self.unsettled_insert[1]:
            self.unsettled_insert = None
        if content(old)!=content(state):
            pending_insert = self.unsettled_insert
            # A complete first snapshot can follow the insertion. A focus change
            # or a different caret by itself is never proof of text entry.
            possible = not native_ended and needs_insert_evidence(old,state)
            self.reset(keep_events=possible)
            self.reading=committed_reading(sample,state) if native_ended else None
            signal,self.input_signal=getattr(self,"input_signal",None),None
            observed=input_matches(signal,old,state,now)
            inserted=inserted_at_caret(old,state,native_ended,observed=observed)
            settled = False
            empty_baseline = old and not old.left and not old.right and not observed and not native_ended
            if empty_baseline:
                possible=False
                self.edit_events.clear()
            elif not inserted and not native_ended:
                settled, self.unsettled_insert = settled_chromium_insert(old, state, pending_insert, now)
            if learning:
                # Uncorroborated appends may trigger suggestions, never training material.
                learnable=inserted and bool(observed or self.reading or
                    (native_ended and old and state.left.startswith(old.left) and
                     re.fullmatch(r"[\u3400-\u9fff]{1,32}",state.left[len(old.left):])))
                self.drafts.observe(old,state,learnable,now,self.reading)
            if self.reading or inserted or settled:
                self.edit_events.clear()
                if self.reading:
                    self.schedule(now, len(self.reading[0]))
                else:
                    base = pending_insert[0] if settled else old.left
                    if inserted and old.head_distance!=state.head_distance:
                        added=state.head_distance-old.head_distance+len(state.left)-len(old.left)
                    else:
                        added=inserted_length(base,state.left)
                    self.schedule(now,added)
            elif not native_ended and self.settings.get("caret_prediction") and moved_inside_text(old,state,self.desktop.prior_anchor_matches):
                self.edit_events.clear()
                self.unsettled_insert = None
                self.schedule(now, caret_only=True)
            elif possible:
                self.await_rolling = bool(old and state and (old.window,old.control)==(state.window,state.control)
                                          and len(old.left)>=256 and len(state.left)>=256)
                self.await_insert_until = now+MAX_AGE
        else:
            if self.await_insert_until:
                if now>self.await_insert_until:
                    self.await_insert_until=0
                elif self.edit_events.confirms(self.desktop,state,now,rolling=self.await_rolling):
                    self.await_insert_until=0
                    self.edit_events.clear()
                    # The event does not report a validated edit length. Use the
                    # usual bounded recent window without learning this text.
                    self.schedule(now,len(state.left))
            if self.visible and state and (refresh_layout or state.rect!=old.rect):
                self.render_candidates(state)
        if self.visible and state:
            words_expired = self.prediction_timer.expire(now)
            proof_expired = self.proof_timer.expire(now)
            if words_expired or proof_expired:
                self.show(state,self.raw_rows)
        if self.future and self.future.done():
            task,self.future=self.future,None
            try:
                rows=task.result()
                if self.job_kind=="learn":
                    if self.job==self.generation and learning and self.learn_version==self.drafts.version:
                        for word,count in rows.items():
                            if word not in self.terms.entries: self.terms.remember(word,count,origin="auto")
                            elif self.terms.entries[word]["state"]!="blocked" and count>self.terms.entries[word]["count"]:
                                self.terms.update(word,count=count)
                        self.learned_version=self.learn_version
                        if rows and self.term_window: self.term_window.refresh()
                elif self.job==self.generation and state:
                    if self.job_kind in ("proof","further"):
                        stage = "首轮" if self.job_kind == "proof" else "补查"
                        self.record(stage, "有候选" if rows else "完成，无候选", self.job_started)
                        if rows:
                            self.show_corrections(state,rows)
                        if self.review and self.review.expand and (self.job_kind=="proof" or isinstance(self.review,IterativeReview)):
                            now = time.monotonic()
                            self.expand_at_started = now
                            self.expand_at = now if isinstance(self.review,IterativeReview) else now + self.settings["proof_dwell_ms"] / 1000
                        else:
                            self.review = None
                            if (getattr(self,"explicit_request",False) and self.job==self.generation
                                            and not self.cancel_prediction.is_set()):
                                self.show_proof_notice(state,"本次没有修改建议")
                    elif rows:
                        self.show_predictions(state,rows)
            except (OSError,RuntimeError,ValueError,KeyError,TypeError,IndexError,HTTPException) as err:
                if self.job==self.generation:
                    if self.job_kind=="learn":
                        self.learned_version=self.learn_version
                        self.status="本次术语学习未完成 · "+type(err).__name__
                        self.tray(gui.NIM_MODIFY)
                        return
                    if self.job_kind in ("proof","further"):
                        self.review = None
                        self.expand_at = 0
                        if state and not self.cancel_prediction.is_set() and not isinstance(err,InterruptedError):
                            reason = str(err) if isinstance(err, IncompleteGeneration) else "本次校对未完成"
                            stage = "首轮" if self.job_kind == "proof" else "补查"
                            self.record(stage, reason, self.job_started)
                            self.show_proof_notice(state, reason)
                    self.status=f"{'校对' if self.job_kind in ('proof','further') else '预测'}失败 · {type(err).__name__}"
                    self.tray(gui.NIM_MODIFY)
        # One model slot. If both timers expired between reads, run the
        # earlier request first. Continuation wins a tie.
        proof_first = self.check_at and self.check_at<self.due and self.backend and not self.future
        if state and not self.handled and now>=self.due and not proof_first:
            word=self.terms.completion(state.left,state.right) or self.engine.completion(state.left,state.right)
            if word:
                self.show_predictions(state,[word])
                self.handled=True
            elif state.composing or not state.left.strip():
                self.handled=True
            elif self.backend and not self.future:
                self.handled=True
                self.job=self.generation
                self.cancel_prediction=threading.Event()
                self.job_kind="continue"
                if (getattr(self,"explicit_request",False) and state.right.strip() and self.backend.proof_chat
                        and self.settings.get("manual_gap",False) and self.settings.get("infill_prediction",True)):
                    self.future=self.pool.submit(manual_gap,self.backend,state.left,state.right,self.cancel_prediction,
                                                self.engine.vocabulary,self.settings["punctuation"])
                else:
                    self.future=self.pool.submit(suggestions,self.backend,state.left,state.right,
                                                self.engine.vocabulary,self.cancel_prediction,self.settings["punctuation"],
                                                self.settings.get("fast_prediction",True),self.settings.get("infill_prediction",True))

        if self.check_at and now>=self.check_at and not self.future and self.backend and state:
            self.check_at=0
            if self.settings["proofread"] and self.backend.proof_chat and automatic_passage(state.left,state.right):
                self.job=self.generation
                self.job_kind="proof"
                self.job_started = time.monotonic()
                self.record("首轮等待", "开始校对", self.scheduled_at)
                self.cancel_prediction=threading.Event()
                across=self.settings["protect_term_across_caret"]
                # Use the same caret-relative protection policy at inference and display.
                self.review = RecentReview(self.backend, state.left, state.right, self.added, self.reading,
                                           self.settings["proof_strategy"], lambda row: self.terms.protects(state.left,row,state.right,across))
                if self.settings.get("iterative_proof"):
                    vocab = self.engine.vocabulary if self.settings.get("spelling_filter") else None
                    self.review = IterativeReview(self.review,self.settings["iterative_prompt"],vocab,
                                                  near_sound=self.settings.get("near_sound",False))
                    self.future = self.pool.submit(self.review.advance,self.cancel_prediction)
                else:
                    self.future = self.pool.submit(initial_review,self.review,self.engine.vocabulary,self.cancel_prediction)

        if self.expand_at and now >= self.expand_at and self.review and not self.future and state:
            self.expand_at = 0
            self.job, self.job_kind = self.generation, "further"
            self.job_started = time.monotonic()
            self.record("补查等待", "开始补查", self.expand_at_started)
            self.cancel_prediction = threading.Event()
            self.future = self.pool.submit(self.review.further, self.cancel_prediction)

        if (learning and not self.terms.error and self.backend and not self.future and self.handled and not self.check_at and not self.expand_at
                and now>=self.drafts.changed+IDLE and self.drafts.version!=self.learned_version):
            samples=self.drafts.samples()
            self.learn_version=self.drafts.version
            if len(samples)<3:
                self.learned_version=self.learn_version
                return
            self.job,self.job_kind=self.generation,"learn"
            self.cancel_prediction=threading.Event()
            self.future=self.pool.submit(learn_batch,self.backend,samples,dict(self.terms.entries),self.cancel_prediction)

    def run(self):
        try:
            next_read=0
            while self.running and not gui.PumpWaitingMessages():
                if self.settings_window: self.settings_window.root.update()
                if self.term_window: self.term_window.root.update()
                if self.manual.root: self.manual.root.update()
                now=time.monotonic()
                if now>=next_read or self.pending or (self.future and self.future.done()):
                    self.tick()
                    next_read=time.monotonic()+(.032 if now<self.fast_until or self.future else .09)
                win32event.MsgWaitForMultipleObjects((),False,15,k.QS_ALLINPUT)
        finally:
            self.manual.close()
            if self.settings_window and self.settings_window.download_dialog:
                self.settings_window.download_dialog.cancel.set()
            self.edit_events.close()
            self.selection.stop()
            self.reset()
            self.cancel_load.set()
            self.hide()
            self.mouse_shortcuts.close()
            self.pool.shutdown(wait=True,cancel_futures=True)
            if self.loading and not self.loading[0].cancelled() and not self.loading[0].exception():
                self.loading[0].result().close()
            if self.backend: self.backend.close()
            self.panel.close()
            self.tray(gui.NIM_DELETE)
            gui.DestroyWindow(self.window)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--test-pid",type=int,help=argparse.SUPPRESS)
    parser.add_argument("--login", action="store_true", help="登录时静默启动")
    shortcuts = parser.add_mutually_exclusive_group()
    shortcuts.add_argument("--enable-startup",action="store_true")
    shortcuts.add_argument("--disable-startup",action="store_true")
    args=parser.parse_args()
    if args.enable_startup or args.disable_startup:
        from .startup import configure
        configure(args.enable_startup)
        return
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    guard=win32event.CreateMutex(None,False,CLASS+(str(args.test_pid) if args.test_pid else ""))
    if api.GetLastError()==183:
        if not args.login:
            hwnd = gui.FindWindow(CLASS+(str(args.test_pid) if args.test_pid else ""),None)
            if hwnd: gui.PostMessage(hwnd,k.WM_APP+2,0,0)
        guard.Close()
        return
    try:
        app = Companion(args.test_pid)
        if not args.login and not args.test_pid and not os.path.isfile(app.settings["model"]):
            app.open_settings()
            app.settings_window.status.set("请选择已有的 GGUF 文件，或点击「下载模型…」。")
        app.run()
    finally:
        guard.Close()


if __name__=="__main__":
    main()

