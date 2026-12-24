"""Visible, repeatable Windows edit/read/assert demo; --self-test runs offscreen."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import ctypes
import os
from pathlib import Path
import sys
import time
import tkinter as tk
from tkinter import ttk

import comtypes
import win32api
import win32con as k
import win32gui as gui
import win32process

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from microsoft_pinyin.__main__ import inserted_at_caret
from microsoft_pinyin.desktop import Caret, CreateObject, uia
from microsoft_pinyin.panel import font
from microsoft_pinyin.terms import DraftWindow


# Each checkpoint specifies the expected editor value and learning samples independently.
STEPS = (
    ("A", "", "原有草稿：", (), "建立基线"),
    ("A", "云母", "原有草稿：云母", ("云母",), "第一次上屏"),
    ("A", "确陷", "原有草稿：云母确陷", ("云母确陷",), "第二次上屏"),
    ("A", "\b\b缺陷", "原有草稿：云母缺陷", ("云母缺陷",), "删掉错词并改正"),
    ("B", "", "", ("云母缺陷",), "切到 B，收好 A 的片段"),
    ("B", "另起一段", "另起一段", ("云母缺陷","另起一段"), "在 B 输入"),
    ("A", "", "原有草稿：云母缺陷", ("云母缺陷","另起一段"), "切回 A，重新建立基线"),
    ("A", "检测", "原有草稿：云母缺陷检测", ("云母缺陷","另起一段","检测"), "续写 A，只收集新输入"),
)


def read_caret(window, edit):
    """UIA may need the editor's UI thread to pump messages during a read."""
    comtypes.CoInitialize()
    try:
        client = CreateObject(uia.CUIAutomation8, interface=uia.IUIAutomation)
        client2 = client.QueryInterface(uia.IUIAutomation2)
        client2.ConnectionTimeout = 500
        client2.TransactionTimeout = 1000
        element = client.ElementFromHandle(edit)
        text = element.GetCurrentPattern(uia.UIA_TextPatternId).QueryInterface(uia.IUIAutomationTextPattern)
        selection = text.GetSelection()
        if selection.Length != 1:
            raise RuntimeError("测试框没有单一选区")
        caret = selection.GetElement(0)
        if caret.CompareEndpoints(0,caret,1):
            raise RuntimeError("测试框内出现了选中文字")
        left, right = text.DocumentRange.Clone(), text.DocumentRange.Clone()
        left.MoveEndpointByRange(1,caret,0)
        right.MoveEndpointByRange(0,caret,1)
        return Caret(window,tuple(element.GetRuntimeId()),(0,0,0,0),
                     left.GetText(256),right.GetText(256).rstrip("\r\n"),"",False)
    finally:
        comtypes.CoUninitialize()


class Demo:
    def __init__(self, root, hidden):
        self.root, self.hidden = root, hidden
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.running = self.passed = False
        root.title("输入验证演示")
        if hidden:
            root.withdraw()
        frame = ttk.Frame(root,padding=16)
        frame.pack(fill="both",expand=True)
        ttk.Label(frame,text="观察两个输入框之间的切换，以及每一步实际读回的内容。").pack(anchor="w")
        self.edits = {}
        self.rich_edit = ctypes.WinDLL("Msftedit.dll")
        height = max(38,round(36*root.winfo_fpixels("1i")/96))
        self.input_font = font(round(height*.55),"Microsoft YaHei UI")
        for name in ("A","B"):
            box = ttk.LabelFrame(frame,text=f"输入框 {name}",padding=4)
            box.pack(fill="x",pady=(7,0))
            host = tk.Frame(box,width=600,height=height)
            host.pack(fill="x")
            edit = gui.CreateWindowEx(k.WS_EX_CLIENTEDGE,"RICHEDIT50W","",
                    k.WS_CHILD|k.WS_VISIBLE|k.ES_AUTOHSCROLL,0,0,600,height,
                    host.winfo_id(),0,win32api.GetModuleHandle(None),None)
            gui.SendMessage(edit,k.WM_SETFONT,self.input_font,1)
            self.edits[name] = edit
            host.bind("<Configure>",lambda e,h=edit:gui.MoveWindow(h,0,0,e.width,e.height,True))
        self.status = tk.StringVar(root,value="点击开始后可直接看演示；切走窗口会停止。")
        ttk.Label(frame,textvariable=self.status).pack(anchor="w",pady=8)
        self.log = tk.Text(frame,width=78,height=13,wrap="word",state="disabled")
        self.log.pack(fill="both",expand=True)
        self.button = ttk.Button(frame,text="开始演示",command=self.start)
        self.button.pack(anchor="e",pady=(8,0))
        root.protocol("WM_DELETE_WINDOW",root.destroy)
        root.update_idletasks()
        self.window = gui.GetAncestor(self.edits["A"],k.GA_ROOT)
        if hidden: root.after(0,self.start)

    def message(self,line):
        self.log.configure(state="normal")
        self.log.insert("end",line+"\n")
        self.log.see("end")
        self.log.configure(state="disabled")
        if self.hidden: print(line,flush=True)

    def guard(self,edit,require_focus=False):
        if (not gui.IsWindow(edit) or gui.GetAncestor(edit,k.GA_ROOT)!=self.window
                or win32process.GetWindowThreadProcessId(edit)[1]!=os.getpid()):
            raise RuntimeError("测试输入框已关闭")
        if not self.hidden and (gui.GetForegroundWindow()!=self.window
                                or (require_focus and gui.GetFocus()!=edit)):
            raise RuntimeError("输入焦点已离开测试框")

    def later(self,ms,callback):
        def run():
            try: callback()
            except Exception as exc: self.finish(False,str(exc))
        self.root.after(1 if self.hidden else ms,run)

    def start(self):
        if self.running: return
        self.running=True
        self.button.state(["disabled"])
        self.log.configure(state="normal"); self.log.delete("1.0","end"); self.log.configure(state="disabled")
        self.drafts=DraftWindow(30)
        self.old=None
        self.index=0
        def initialize():
            for name,edit in self.edits.items():
                self.guard(edit)
                gui.SendMessage(edit,k.WM_SETTEXT,0,"原有草稿：" if name=="A" else "")
                gui.SendMessage(edit,0xB1,-1,-1)  # EM_SETSEL: caret at end
            self.step()
        self.later(60,initialize)

    def step(self):
        if self.index==len(STEPS):
            self.finish(True,f"{self.index} 个检查点全部通过")
            return
        name,keys,_,_,label=STEPS[self.index]
        edit=self.edits[name]
        self.guard(edit)
        if not self.hidden: gui.SetFocus(edit)
        self.status.set(f"{self.index+1}/{len(STEPS)}  {label}")
        def type_one(i):
            self.guard(edit,True)
            if i<len(keys):
                if keys[i]=="\b":
                    self.drafts.backspace(self.old)
                    gui.SendMessage(edit,k.WM_KEYDOWN,k.VK_BACK,1)
                    gui.SendMessage(edit,k.WM_KEYUP,k.VK_BACK,0xC0000001)
                else:
                    gui.SendMessage(edit,k.WM_CHAR,ord(keys[i]),1)
                self.later(190,lambda:type_one(i+1))
            else:
                future=self.pool.submit(read_caret,self.window,edit)
                def verify(deadline):
                    if not future.done():
                        if time.monotonic()>deadline: raise RuntimeError("等待 UI Automation 超时")
                        self.later(20,lambda:verify(deadline))
                        return
                    self.guard(edit,True)
                    state=future.result()
                    _,_,expected,samples,_=STEPS[self.index]
                    if state.left!=expected or state.right:
                        raise RuntimeError(f"预期 {expected!r}，读回 {state.left!r} | {state.right!r}")
                    inserted=inserted_at_caret(self.old,state,observed=bool(keys))
                    self.drafts.observe(self.old,state,inserted,time.monotonic())
                    actual=self.drafts.samples()
                    if actual!=samples: raise RuntimeError(f"片段预期 {samples!r}，读回 {actual!r}")
                    self.message(f"✓ {label}　{name} 读回「{state.left}」\n   学习片段：{' / '.join(actual) or '空'}")
                    self.old=state
                    self.index+=1
                    self.later(850,self.step)
                verify(time.monotonic()+4)
        self.later(250,lambda:type_one(0))

    def finish(self,passed,text):
        self.running=False
        self.passed=passed
        self.status.set(text)
        self.message(text)
        self.button.configure(text="重新演示")
        self.button.state(["!disabled"])
        if self.hidden: self.root.after_idle(self.root.destroy)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--self-test",action="store_true",help="隐藏窗口并检查定向输入和 UIA 读回")
    args=parser.parse_args()
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    root=tk.Tk()
    demo=Demo(root,args.self_test)
    try: root.mainloop()
    finally:
        demo.pool.shutdown(wait=True,cancel_futures=True)
        gui.DeleteObject(demo.input_font)
    return int(args.self_test and not demo.passed)


if __name__=="__main__":
    sys.exit(main())
