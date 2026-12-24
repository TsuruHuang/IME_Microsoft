"""Explicit local writing actions while a live UIA text selection is retained."""
import threading
import time

import win32gui
import win32api
import win32con

from .proofread import Correction, IncompleteGeneration, MODES, rewrite, preserves_quantities
from .terms import valid_term
from .desktop import STALE_TARGET
from .proof_options import option_labels, proof_options, revised
from .iterative_review import ITERATIVE, IterativeReview
from .recent_proof import RecentReview


def check_selection(backend, text, cancel):
    return next(iter(proof_options(backend,text,"",cancel,strategy="充分复核",selection=True)),None)


class SelectionTools:
    def __init__(self, app):
        self.app = app
        self.verification = None
        self.target = None
        self.job = None
        self.rounds = None
        self.partial_notice = ""
        self.cancel = None
        self.phase = "idle"
        self.patch = None
        self.preview = ""
        self.page = 0
        self.options = []

    def stop(self):
        self.verification=None
        self.stop_job()
        if self.target:
            self.app.hide()
        self.target = None
        self.options = []
        self.patch = None
        self.preview = ""

    def dismiss(self):
        self.stop_job()
        self.preview=""
        self.patch=None
        self.phase = "hidden"
        self.app.hide()

    def stop_job(self):
        if self.cancel:
            self.cancel.set()
            if self.app.backend:
                self.app.backend.interrupt(self.cancel)
        self.job = self.cancel = None
        self.rounds = None

    def observe(self, state):
        if not state.same_range(self.target):
            self.stop()
            self.target=state
            self.phase="settling"
            self.due=time.monotonic()+.14
        elif state.rect!=self.target.rect:
            self.target=state
            if self.phase not in ("settling","hidden"): self.render()
        if self.phase=="settling" and time.monotonic()>=self.due and not win32api.GetAsyncKeyState(win32con.VK_LBUTTON)&0x8000:
            self.phase="menu"
            self.render()
        if self.job and self.job.done() and not win32api.GetAsyncKeyState(win32con.VK_LBUTTON)&0x8000:
            job,self.job=self.job,None
            try:
                result=job.result()
                context = self.app.desktop.selection_context(state) if result else None
                if result and context is None:
                    raise ValueError("选区位置无法确认")
                left,right = context[1:] if context else ("","")
                if isinstance(result,list):
                    if self.rounds:
                        result=option_labels(state.text,result)
                    self.options=[e for e in result if not self.app.terms.protects(left + state.text,e,right)]
                    if self.rounds and self.rounds.expand and len(self.options)==len(result):
                        self.job=self.app.pool.submit(self.rounds.advance,self.cancel)
                    result=self.patch if self.patch in self.options else next(iter(self.options),None)
                elif isinstance(result,str) and self.app.terms.protects_rewrite(left,state.text,right,result):
                    raise ValueError("改写涉及个人术语，已保留原文")
                if isinstance(result,Correction):
                    if result!=self.patch:
                        self.page=0
                    self.patch=result
                    start=len(self.target.text)-len(result.prefix+result.trailing)
                    result=self.target.text[:start]+result.insert+result.trailing
                if result and not preserves_quantities(left+state.text+right,left+result+right):
                    raise ValueError("改写改变了数字、单位或数量关系，已保留原文")
                if not result or result==self.target.text:
                    self.phase,self.note="notice","未发现需要修改的文字"
                else:
                    self.phase,self.preview="preview",result
            except Exception as exc:
                reason=f"未能生成 · {type(exc).__name__}"
                if isinstance(exc,ValueError):
                    reason=str(exc) if isinstance(exc,IncompleteGeneration) or str(exc).startswith(("改写","模型未返回","选区位置")) else "未能解析本次结果"
                if self.rounds and self.patch and self.preview:
                    self.partial_notice="后续检查未完成"
                else:
                    self.phase,self.note="notice",reason
            if self.job is None:
                self.cancel=self.rounds=None
            self.render()

    def verify(self,state):
        target,anchor,before,after,started=self.verification
        try:
            confirmed=self.app.desktop.selection_matches(target,anchor,before,after,state)
        except STALE_TARGET:
            confirmed=False
        same=state and (state.window,state.control)==(target.window,target.control)
        if not confirmed and (state is None or same) and time.monotonic()-started<.75:
            return
        self.verification=None
        unchanged=not confirmed and target.same_range(state)
        reason="已读回修改" if confirmed else "原文未变" if unchanged else "未能确认写回，请核对正文"
        self.app.record("框选写回",reason,started)
        if unchanged:
            self.target=state
            self.phase,self.note="notice","编辑器未采用此项"
            self.render()
        elif not confirmed:
            self.app.status=reason
            self.app.tray(win32gui.NIM_MODIFY)

    def render(self):
        if self.phase=="menu":
            choices=[("改写",mode) for mode in MODES]
            if valid_term(self.target.text):
                choices.append(("术语","记住这个词"))
            choices.append(("校对","检查错字"))
        elif self.phase=="working":
            choices=[("本机处理中","取消")]
        elif self.phase=="preview":
            status=self.partial_notice or ("仍在检查" if self.job else "预览")
            choices=[(status,"采用"),("","重选"),("","取消")]
            if len(self.options)>1:
                choices.extend((f"方案 {i}",e.label) for i,e in enumerate(self.options,1))
            if self.page: choices.append(("","上一页"))
            # Layout will calculate the number of pages for the current DPI.
            choices.append(("","下一页"))
        else:
            choices=[(self.note,"重选"),("","取消")]
        self.app.show_actions(self.target,choices,self.preview if self.phase=="preview" else "",self.page)

    def click(self, action):
        current=self.app.desktop.snapshot(include_selection=True)
        if not self.target or not self.target.same_range(current) or self.app.native.find():
            self.stop()
            return
        if action=="取消":
            self.dismiss()
        elif action=="记住这个词":
            try:
                self.app.terms.remember(current.text)
                if self.app.term_window: self.app.term_window.refresh()
                self.note="已加入个人术语"
            except (ValueError,OSError) as err:
                self.note=str(err)
            self.phase="notice"
            self.render()
        elif self.phase=="preview" and any(e.label==action for e in self.options):
            self.patch=next(e for e in self.options if e.label==action)
            self.preview=revised(current.text,self.patch)
            self.page=0
            self.render()
        elif action=="采用" and self.preview:
            # The popup never takes focus; recheck the live field and both endpoints.
            try:
                context=self.app.desktop.selection_context(current)
            except STALE_TARGET:
                context=None
            if not context:
                self.stop_job()
                self.phase,self.note="notice","选区位置无法确认，请重新选择"
                self.render()
                return
            anchor,left,right=context
            before,after=self.preview,""
            protected=(self.app.terms.protects(left+current.text,self.patch,right) if self.patch else
                       self.app.terms.protects_rewrite(left,current.text,right,self.preview))
            unsafe=not preserves_quantities(left+current.text+right,left+self.preview+right)
            if protected or unsafe:
                self.stop_job()
                self.options=[]
                self.preview=""
                self.patch=None
                self.phase,self.note="notice",("数量关系变化，已保留原文" if unsafe else "修改涉及个人术语，已保留原文")
                self.render()
                return
            if self.patch:
                after=self.patch.trailing
                if after: before=before[:-len(after)]
                self.app.desktop.replace_prefix(current,self.patch.prefix,self.patch.insert,after)
            else:
                self.app.desktop.replace_selection(current,self.preview)
            self.verification=current,anchor,left+before,after+right,time.monotonic()
            self.dismiss()
        elif action in ("上一页","下一页"):
            self.page=max(0,min(self.page+(1 if action=="下一页" else -1),self.app.panel.pages-1))
            self.render()
        elif action=="重选":
            self.stop_job()
            self.options=[]
            self.patch=None
            self.preview=""
            self.phase="menu"
            self.render()
        elif action=="检查错字" or action in MODES:
            if not self.app.backend:
                self.phase,self.note="notice","本地模型尚未就绪"
            else:
                self.stop_job()
                self.partial_notice=""
                self.preview=""
                self.patch=None
                self.options=[]
                self.cancel=threading.Event()
                args=(self.app.backend,self.target.text)
                if action=="检查错字":
                    if not self.app.backend.proof_chat:
                        self.phase,self.note="notice","当前模型不支持结构化校对"
                        self.render()
                        return
                    strategy=self.app.settings["selection_strategy"]
                    if strategy==ITERATIVE:
                        selected=self.target.text
                        review=RecentReview(self.app.backend,selected,"",len(selected),None,strategy,
                                            lambda _:False,selection=True)
                        self.rounds=IterativeReview(review,"")
                        self.job=self.app.pool.submit(self.rounds.advance,self.cancel)
                    else:
                        self.job=self.app.pool.submit(proof_options,self.app.backend,self.target.text,"",self.cancel,
                                                      strategy=strategy,selection=True)
                else:
                    self.job=self.app.pool.submit(rewrite,*args,action,self.cancel)
                self.phase="working"
            self.render()

