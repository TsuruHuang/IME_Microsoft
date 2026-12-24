"""Explicit tools for foreground apps without a trustworthy caret. Results only leave via Copy."""
import threading
import time
import tkinter as tk
from tkinter import ttk

import win32api
import win32clipboard as clipboard
import win32gui
import win32process

from .continuation import suggestions
from .desktop import send_keys, user32
from .iterative_review import ITERATIVE, IterativeReview
from .proof_options import option_labels, revised
from .recent_proof import RecentReview


def copied_selection(target, previous):
    """None means no new clipboard data yet. Empty means no usable text from this app."""
    if not previous or user32.GetClipboardSequenceNumber() in (0, previous):
        return None
    try:
        clipboard.OpenClipboard()
    except win32gui.error:
        return None
    try:
        if user32.GetClipboardSequenceNumber() in (0, previous):
            return None
        owner = clipboard.GetClipboardOwner()
        if (not owner or win32process.GetWindowThreadProcessId(owner)[1] != target.pid
                or not clipboard.IsClipboardFormatAvailable(13)):
            return ""
        text = clipboard.GetClipboardData(13)
        return text if isinstance(text, str) and len(text) <= 600 else ""
    except win32gui.error:
        return ""
    finally:
        clipboard.CloseClipboard()


def term_matches(entries, query):
    query = query.strip().casefold()
    matches = [(word, row.get("code", "")) for word, row in entries.items()
               if row.get("state") != "blocked" and
               (query in word.casefold() or query in row.get("code", "").casefold())]
    return sorted(matches, key=lambda pair: (not pair[0].casefold().startswith(query),
                                              not pair[1].casefold().startswith(query), pair[0].casefold()))


class ManualTools:
    def __init__(self, app):
        self.app = app
        self.pending = self.root = self.future = self.token = self.rounds = None
        self.rows = []

    def request(self, target, chord=None):
        self.pending = target, chord, time.monotonic() + 1.5, None

    def capture(self):
        target, chord, deadline, sequence = self.pending
        if self.app.desktop.manual_target() != target or self.app.native.find():
            self.pending = None
            if chord is None:
                self.open("", set(self.app.disabled_here))
            return
        now = time.monotonic()
        if sequence is None:
            keys = (16, 17, 18, 91, 92) + ((chord[1],) if chord else ())
            held = any(win32api.GetAsyncKeyState(key) & 0x8000 for key in keys)
            if held and now < deadline:
                return
            text = "" if held else self.app.desktop.manual_selection(target)
            if text is None:
                sequence = user32.GetClipboardSequenceNumber()
                if (sequence and self.app.desktop.manual_target() == target and
                        send_keys(target.window, [(17, 0, 0), (67, 0, 0), (67, 0, 2), (17, 0, 2)])):
                    self.pending = target, chord, now + .55, sequence
                    return
        else:
            text = copied_selection(target, sequence)
            if text is None and now < deadline:
                return
        self.pending = None
        if self.app.desktop.manual_target() == target:
            self.open(text or "", set(self.app.disabled_here))

    def open(self, source, disabled):
        self.root = tk.Tk()
        root = self.root
        root.title("微软拼音助手 · 手动工具")
        root.minsize(440, 320)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(3, weight=1)
        frame = ttk.Frame(root, padding=10)
        frame.grid(sticky="nsew", column=0, row=3)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)
        frame.rowconfigure(4, weight=1)
        ttk.Label(frame, text="选中文字（可粘贴或编辑，最多 600 字）").grid(sticky="w")
        self.source = tk.Text(frame, height=4, width=54, wrap="word")
        self.source.grid(row=1, column=0, sticky="nsew", pady=4)
        self.source.insert("1.0", source)
        self.original = source
        self.source.edit_modified(False)
        self.source.bind("<<Modified>>", self.edited)
        buttons = ttk.Frame(frame)
        buttons.grid(row=2, column=0, sticky="w")
        for action, restriction in (("逐轮纠错", "no_proof_apps"), ("手动续写", "no_prediction_apps"), ("术语查询", None)):
            ttk.Button(buttons, text=action, command=lambda a=action: self.start(a),
                       state="disabled" if restriction in disabled else "normal").pack(side="left", padx=2)
        self.note = tk.StringVar(root, "已取得本次选区" if source else "未取得可用选区，可直接输入、粘贴或查询术语")
        ttk.Label(frame, textvariable=self.note).grid(row=3, column=0, sticky="w", pady=(8, 2))
        self.listbox = tk.Listbox(frame, height=5, exportselection=False)
        self.listbox.grid(row=4, column=0, sticky="nsew")
        self.preview = tk.Text(frame, height=3, wrap="word", state="disabled")
        self.preview.grid(row=5, column=0, sticky="ew", pady=4)
        self.listbox.bind("<<ListboxSelect>>", lambda _: self.show_preview())
        bottom = ttk.Frame(frame)
        bottom.grid(row=6, column=0, sticky="e")
        ttk.Button(bottom, text="复制所选结果", command=self.copy).pack(side="left")
        ttk.Button(bottom, text="关闭", command=self.close).pack(side="left", padx=3)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Escape>", lambda _: self.close())
        root.lift()
        self.source.focus_force()
        self.opened = time.monotonic()

    def active(self):
        # Allow the window manager to complete activation of the new Tk window.
        if time.monotonic() - self.opened < .4:
            return True
        return win32gui.GetForegroundWindow() == win32gui.GetAncestor(self.root.winfo_id(), 2)

    def cancel(self):
        if self.token:
            self.token.set()
            if self.app.backend:
                self.app.backend.interrupt(self.token)
        self.future = self.token = self.rounds = None

    def close(self):
        self.cancel()
        self.pending = None
        if self.root:
            self.root.destroy()
            self.root = None
        self.rows = []

    def edited(self, _event):
        if self.source.edit_modified():
            self.source.edit_modified(False)
            self.cancel()
            self.populate([])
            self.note.set("文字已更新，请选择操作")

    def populate(self, rows):
        chosen = self.listbox.curselection()
        index = chosen[0] if chosen and chosen[0] < len(rows) else 0
        self.rows = rows
        self.listbox.delete(0, "end")
        for label, _ in rows:
            self.listbox.insert("end", label)
        if rows:
            self.listbox.selection_set(index)
        self.show_preview()

    def show_preview(self):
        indices = self.listbox.curselection()
        value = self.rows[indices[0]][1] if indices else ""
        self.preview.configure(state="normal")
        self.preview.delete("1.0", "end")
        self.preview.insert("1.0", value)
        self.preview.configure(state="disabled")

    def copy(self):
        selected = self.listbox.curselection()
        if selected and self.original == self.source.get("1.0", "end-1c"):
            self.root.clipboard_clear()
            self.root.clipboard_append(self.rows[selected[0]][1])
            self.note.set("已复制，可回原输入框粘贴")

    def start(self, action):
        self.cancel()
        self.populate([])
        self.original = text = self.source.get("1.0", "end-1c")
        if len(text) > 600:
            self.note.set("请将选区缩短到 600 字以内")
            return
        if action == "术语查询":
            self.populate([(f"{word}  {code}", word) for word, code in term_matches(self.app.terms.entries, text)])
            self.note.set(f"找到 {len(self.rows)} 个个人术语")
            return
        if not text.strip() or not self.app.backend:
            self.note.set("请先输入文字" if not text.strip() else "本地模型尚未就绪")
            return
        self.token = threading.Event()
        if action == "逐轮纠错":
            if not self.app.backend.proof_chat:
                self.note.set("当前模型不支持结构化校对")
                return
            review = RecentReview(self.app.backend, text, "", len(text), None, ITERATIVE,
                                  lambda edit: self.app.terms.protects(text, edit), selection=True)
            self.rounds = IterativeReview(review, "")
            self.future = self.app.pool.submit(self.rounds.advance, self.token)
        else:
            self.future = self.app.pool.submit(suggestions, self.app.backend, text, "", self.app.engine.vocabulary,
                                               self.token, self.app.settings["punctuation"],
                                               self.app.settings["fast_prediction"])
        self.note.set("正在本机处理…")

    def poll(self):
        if not self.future or not self.future.done():
            return
        future, self.future = self.future, None
        try:
            results = future.result()
            if self.rounds:
                edits = option_labels(self.original, results)
                self.populate([(edit.label, revised(self.original, edit)) for edit in edits])
                if self.rounds.expand:
                    self.future = self.app.pool.submit(self.rounds.advance, self.token)
                    self.note.set(f"已显示 {len(edits)} 项，正在检查下一处")
                    return
                self.note.set("选择要复制的修订全文" if edits else "本次没有修改建议")
            else:
                self.populate([(s.label, s.insert) for s in results])
                self.note.set("选择要复制的续写文字" if results else "本次没有续写建议")
        except Exception as exc:
            self.note.set(f"本轮未完成 · {type(exc).__name__}")
