"""Glossary editor and explicit native phrase sync."""
import re
import tkinter as tk
from tkinter import font, messagebox, ttk

from .native_terms import NativePhrases
from .terms import valid_term

STATES={"local":"待同步","owned":"已同步","external":"系统已有","adding":"待核对","removing":"待撤销","blocked":"不再学习"}


def native_key(word,entry):
    return entry["code"],entry["slot"],word


def check_key(code,slot):
    if not re.fullmatch("[a-z]{1,32}",code) or slot not in range(1,10):
        raise ValueError("触发码请输入 1–32 个小写字母，位置请输入 1–9")


def preview(book,words,system):
    occupied={(c,s):w for c,s,w in system}
    plans=[]
    for word in words:
        key=native_key(word,book.entries[word])
        c,s,w=key
        if key not in system and book.entries[word]["state"] in ("adding","removing","owned","external"):
            book.update(word,state="local")
        if book.entries[word]["state"]=="blocked": continue
        if key in system and book.entries[word]["state"]=="adding": action="待核对来源"
        elif key in system: action="系统已有"
        elif not re.fullmatch("[a-z]{1,32}",c): action="请编辑触发码"
        elif (c,s) in occupied or any(code==c and term==w for code,_,term in system): action="冲突，跳过"
        else:
            action="添加"
            occupied[c,s]=w
        plans.append((key,action))
    return plans


def synchronize(book,native,key,action):
    word=key[2]
    if action in ("确认由助手添加","确认原来已有"):
        if book.entries[word]["state"]!="adding" or key not in native.scan():
            raise ValueError("词条已变化，请重新预览")
        book.update(word,state="owned" if action=="确认由助手添加" else "external")
        return
    if action=="系统已有":
        if key not in native.scan(): raise ValueError("系统清单已改变，请重新预览")
        if book.entries[word]["state"] not in ("owned","removing","adding"): book.update(word,state="external")
    if action=="添加":
        book.update(word,state="adding")
        added=native.add(key)
        book.update(word,state="owned" if added else "external")


def undo(book,native,word):
    row=book.entries[word]
    if row["state"] not in ("owned","removing"): raise ValueError("只能撤销本助手已同步的词条")
    book.update(word,state="removing")
    native.remove(native_key(word,row))
    book.update(word,state="local")


class TermWindow:
    def __init__(self,app):
        self.app=app
        self.book=app.terms
        self.root=tk.Tk()
        self.root.title("个人术语")
        # ttk's Windows theme can retain a 20-pixel row even when the font scales.
        # Use the actual CJK UI font and scale whitespace from points as well.
        body_font = font.nametofont("TkDefaultFont",root=self.root).copy()
        if "Microsoft YaHei UI" in font.families(self.root):
            body_font.configure(family="Microsoft YaHei UI")
        self.body_font = body_font
        gap = max(2,round(self.root.winfo_fpixels("2.5p")))
        style = ttk.Style(self.root)
        style.configure("Glossary.Treeview",font=body_font,rowheight=body_font.metrics("linespace")+2*gap)
        style.configure("Glossary.Treeview.Heading",font=body_font,padding=(gap,gap))
        frame=ttk.Frame(self.root,padding=(2*gap,2*gap))
        frame.pack(fill="both",expand=True)
        self.learn=tk.BooleanVar(self.root,value=app.settings["learn_terms"])
        self.limit=tk.StringVar(self.root,value=str(app.settings["term_window"]))
        bar=ttk.Frame(frame)
        bar.pack(fill="x")
        ttk.Checkbutton(bar,text="本机空闲时学习术语",variable=self.learn).pack(side="left")
        ttk.Label(bar,text="最近片段数").pack(side="left",padx=(2*gap,gap))
        ttk.Spinbox(bar,from_=3,to=100,textvariable=self.limit,width=5).pack(side="left")
        ttk.Button(bar,text="应用",command=lambda:self.action(self.apply)).pack(side="left",padx=6)
        ttk.Label(frame,text="自动学习从至少三个不同片段中筛选专名和术语。原句只保留在内存。").pack(anchor="w",pady=(gap,2*gap))
        table=ttk.Frame(frame)
        table.pack(fill="both",expand=True)
        self.grid=ttk.Treeview(table,style="Glossary.Treeview",columns=("term","code","slot","count","origin","state"),show="headings",height=8)
        for col,label,width in zip(self.grid["columns"],("术语","触发码","位置","片段数¹","来源","状态"),(145,125,45,58,64,68)):
            anchor="w" if col in ("term","code") else "center"
            self.grid.heading(col,text=label,anchor=anchor)
            content_width = {"origin":"自动学习","state":"系统已有"}.get(col,label)
            minimum=max(body_font.measure(label),body_font.measure(content_width))+2*gap
            self.grid.column(col,width=max(minimum,round(self.root.winfo_fpixels(f"{width*.75}p"))),
                             minwidth=minimum,anchor=anchor,stretch=col in ("term","code"))
        scroll=ttk.Scrollbar(table,orient="vertical",command=self.grid.yview)
        self.grid.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right",fill="y")
        self.grid.pack(side="left",fill="both",expand=True)
        self.grid.bind("<<TreeviewSelect>>",self.select)
        self.word=tk.StringVar(self.root)
        self.code=tk.StringVar(self.root)
        self.slot=tk.StringVar(self.root,value="2")
        bar=ttk.Frame(frame)
        bar.pack(fill="x",pady=(2*gap,gap))
        for title,var,width in (("术语",self.word,16),("触发码",self.code,14),("位置",self.slot,3)):
            ttk.Label(bar,text=title).pack(side="left")
            ttk.Entry(bar,textvariable=var,width=width).pack(side="left",padx=(gap,2*gap),fill="x",expand=var is not self.slot)
        ttk.Button(bar,text="保存词条",command=lambda:self.action(self.save)).pack(side="left",padx=(0,gap))
        ttk.Button(bar,text="新建",command=self.new).pack(side="left")
        bar=ttk.Frame(frame)
        bar.pack(fill="x")
        for title,callback in (("预览并同步所选",self.sync),("撤销所选同步",self.rollback),("不再学习",self.block),("移除本地词",self.forget)):
            ttk.Button(bar,text=title,command=lambda f=callback:self.action(f)).pack(side="left",padx=(0,gap))
        self.note=tk.StringVar(self.root,value=self.book.error or "¹ 在一个学习窗口内已核实的最大片段数。可按 Ctrl 或 Shift 多选。")
        note=ttk.Label(frame,textvariable=self.note)
        note.pack(anchor="w",pady=(2*gap,0))
        frame.bind("<Configure>",lambda event:note.configure(wraplength=max(100,event.width-4*gap)))
        self.root.protocol("WM_DELETE_WINDOW",self.root.withdraw)
        self.refresh()

    def refresh(self):
        selection=self.grid.selection()
        self.grid.delete(*self.grid.get_children())
        for w,v in sorted(self.book.entries.items()):
            origin={"auto":"自动学习","manual":"手动"}.get(v.get("origin"),"未记录")
            self.grid.insert("","end",iid=w,values=(w,v["code"],v["slot"],v["count"],origin,STATES[v["state"]]))
        self.grid.selection_set([w for w in selection if self.grid.exists(w)])

    def select(self,event=None):
        words=self.grid.selection()
        if len(words)==1:
            w=words[0]; v=self.book.entries[w]
            self.word.set(w); self.code.set(v["code"]); self.slot.set(str(v["slot"]))

    def action(self,func):
        try:
            func()
        except Exception as exc:
            self.note.set(str(exc))
            messagebox.showerror("个人术语",str(exc),parent=self.root)
        finally:
            self.refresh()

    def new(self):
        self.grid.selection_remove(*self.grid.selection())
        self.word.set(""); self.code.set(""); self.slot.set("2")

    def apply(self):
        count=int(self.limit.get())
        if not 3<=count<=100: raise ValueError("最近片段数可设为 3–100")
        self.app.set_learning(self.learn.get(),count)
        self.note.set("自动学习设置已保存")

    def save(self):
        from .terms import default_code
        word=self.word.get().strip()
        if not valid_term(word): raise ValueError("请输入 2–32 个字符的术语")
        code=self.code.get().strip().lower() or default_code(word)
        slot=int(self.slot.get()); check_key(code,slot)
        chosen=self.grid.selection()
        previous=chosen[0] if len(chosen)==1 else word
        old=self.book.entries.get(previous,{})
        if old.get("state") in ("owned","removing","adding"): raise ValueError("请先核对或撤销同步，再修改触发码")
        entry=dict(code=code,slot=slot,count=old.get("count",1),state="local",origin="manual")
        self.book.put(word,entry,previous if previous in self.book.entries else None)
        self.grid.selection_remove(*self.grid.selection())
        self.note.set("本地已保存："+word)

    def selected(self):
        words=self.grid.selection()
        if not words: raise ValueError("请先选中词条，可多选")
        return words

    def sync(self):
        words=self.selected()
        native=NativePhrases()
        plans=preview(self.book,words,native.scan())
        if not plans: raise ValueError("所选词条已设为不再学习")
        dialog=tk.Toplevel(self.root)
        dialog.title("预览同步到微软拼音的词条")
        dialog.transient(self.root)
        body=ttk.Frame(dialog,padding=10)
        body.pack(fill="both",expand=True)
        listing=tk.Listbox(body,width=64,height=min(16,len(plans)))
        scroll=ttk.Scrollbar(body,command=listing.yview)
        listing.configure(yscrollcommand=scroll.set)
        listing.grid(row=0,column=0,columnspan=2,sticky="nsew");scroll.grid(row=0,column=2,sticky="ns")
        for (c,s,w),action in plans: listing.insert("end",f"{w}    {c}    第 {s} 位    {action}")
        accepted=False
        def confirm():
            nonlocal accepted
            accepted=True
            dialog.destroy()
        ttk.Button(body,text="取消",command=dialog.destroy).grid(row=1,column=0,sticky="e",pady=(8,0))
        ttk.Button(body,text="同步",command=confirm).grid(row=1,column=1,sticky="e",pady=(8,0))
        dialog.attributes("-topmost",True)
        dialog.lift();dialog.grab_set();dialog.wait_window()
        if not accepted: return
        for key,action in plans:
            if action=="待核对来源":
                answer=messagebox.askyesnocancel("核对原生短语来源",
                    f"「{key[2]}」已存在于微软拼音。是否确认由助手上次添加？\n"
                    "是：允许今后撤销。否：标为系统原有。取消：保留待核对。",
                    parent=self.root)
                if answer is None: continue
                action="确认由助手添加" if answer else "确认原来已有"
            synchronize(self.book,native,key,action)
        self.note.set("同步完成。已有词条保留，冲突项可修改触发码或位置后重试。")

    def rollback(self):
        words=self.selected()
        if any(self.book.entries[w]["state"] not in ("owned","removing") for w in words):
            raise ValueError("请选择本助手已同步的词条")
        if not messagebox.askokcancel("撤销原生同步","从微软自定义短语移除以下词条，本地术语保留。\n"+"\n".join(words),parent=self.root): return
        native=NativePhrases()
        for word in words: undo(self.book,native,word)
        self.note.set("已撤销同步")

    def discard(self,block):
        words=self.selected()
        if any(self.book.entries[w]["state"] in ("owned","removing","adding") for w in words):
            raise ValueError("所选词条含已同步或待核对项，请先核对并撤销")
        for word in words:
            if block: self.book.update(word,state="blocked")
            else: self.book.put(word,None)
        self.note.set("已更新本地术语")

    def block(self): self.discard(True)
    def forget(self): self.discard(False)
