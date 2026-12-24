"""Tray settings. Each task has one page and one source of truth for its controls."""
from pathlib import Path
import re
import tkinter as tk
from tkinter import filedialog, font, messagebox, ttk

from .backend import devices, installed_models
from .iterative_review import DEFAULT_PROMPT, ITERATIVE
from .preferences import APP_LISTS, NUMERIC, SIZE_FIELDS, SIZE_PRESETS, app_names, parse_key
from .proof_options import STRATEGIES

DESCRIPTIONS = {
    ITERATIVE: "每轮找一处，最多三轮。建议按发现顺序出现，可单独采用。",
    "快速": "优先给出模型提出的局部修改，减少复核。",
    "平衡": "先查最近输入，保留首条建议，再按需补查当前句段。",
    "充分复核": "扩大检查范围，并交换备选顺序再次比较。等待时间通常较长。",
}
PAGES = ("自动纠错", "框选检查", "续词方式", "候选栏", "快捷键", "按应用", "本地模型")


class SettingsWindow:
    def __init__(self, current, apply, capabilities="", profile=None):
        self.current, self.apply = dict(current), apply
        self.root = root = tk.Tk()
        self._traces = []
        root.bind("<Destroy>",self._release_traces,add="+")
        root.title("微软拼音助手设置")
        self.download_dialog = None
        self.profile = profile or {}
        self.profile_model = current["model"]
        self.status = tk.StringVar(root, "")
        self.runtime = tk.StringVar(root, capabilities)
        self.numbers, self.flags, self.pages = {}, {}, {}
        style = ttk.Style(root)
        self.body_font = font.nametofont("TkDefaultFont", root=root)
        family = self.body_font.actual("family")
        size = abs(self.body_font.actual("size"))
        bg = style.lookup("TFrame", "background") or "#f0f0f0"
        style.configure("Heading.TLabel", font=(family, size+6, "bold"), foreground="#182939")
        style.configure("Section.TLabel", font=(family, size, "bold"), foreground="#1a3447")
        style.configure("Hint.TLabel", foreground="#495d6c")
        style.configure("Settings.Treeview", rowheight=self.body_font.metrics("linespace")+root.winfo_pixels("12p"),
                        background="#eef3f7", fieldbackground="#eef3f7", foreground="#263d4b")
        style.map("Settings.Treeview", background=[("selected","#d1e6f4")], foreground=[("selected","#103d5b")])
        self.nav = ttk.Treeview(root, show="tree", selectmode="browse", style="Settings.Treeview", height=len(PAGES))
        self.nav.column("#0", width=root.winfo_pixels("83p"), stretch=False)
        self.nav.grid(row=0, column=0, sticky="nsew")
        root.columnconfigure(1, weight=1)
        root.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(root, background=bg, highlightthickness=0, borderwidth=0)
        self.canvas.grid(row=0, column=1, sticky="nsew")
        self.scroll = ttk.Scrollbar(root, orient="vertical", command=self.canvas.yview)
        self.scroll.grid(row=0, column=2, sticky="ns")
        self.canvas.configure(yscrollcommand=self.scroll.set)
        self.content = ttk.Frame(self.canvas, padding=("15p","11p","15p","12p"))
        self.content.columnconfigure(0, weight=1)
        self.panel = self.canvas.create_window(0, 0, window=self.content, anchor="nw")
        self.canvas.bind("<Configure>", self._resize_canvas)
        self.content.bind("<Configure>", self._size_content)
        root.bind("<MouseWheel>", self._wheel, add="+")
        for name in PAGES:
            self.nav.insert("", "end", iid=name, text=name)
            page = ttk.Frame(self.content)
            page.columnconfigure(0, weight=1)
            self.pages[name] = page
            ttk.Label(page, text=name, style="Heading.TLabel").grid(row=0,column=0,sticky="w",pady=(0,"10p"))

        self.model=tk.StringVar(root,current["model"])
        self._proof_page()
        self._selection_page()
        self._prediction_page()
        self._appearance_page()
        self._keys_page()
        self._apps_page()
        self._model_page()
        self._watch_edits()
        self._watch(self.model,self._refresh_mode)
        ttk.Separator(root).grid(row=1,column=0,columnspan=3,sticky="ew")
        footer = ttk.Frame(root,padding=("10p","7p"))
        footer.grid(row=2,column=0,columnspan=3,sticky="ew")
        footer.columnconfigure(0,weight=1)
        ttk.Label(footer,textvariable=self.status,style="Hint.TLabel",wraplength=root.winfo_pixels("230p")).grid(row=0,column=0,sticky="w")
        self.button = ttk.Button(footer,text="应用",command=self.submit)
        self.button.grid(row=0,column=1,padx=(0,6))
        ttk.Button(footer,text="关闭",command=root.withdraw).grid(row=0,column=2)
        self.nav.bind("<<TreeviewSelect>>", self._show_page)
        self.nav.selection_set(PAGES[0])
        self.nav.focus(PAGES[0])
        self._show_page()
        scale = root.winfo_fpixels("1i") / 96
        w = min(round(700*scale), root.winfo_screenwidth()-32)
        h = min(round(530*scale), root.winfo_screenheight()-80)
        root.geometry(f"{w}x{h}")
        root.minsize(min(w,round(510*scale)), min(h,round(330*scale)))
        root.protocol("WM_DELETE_WINDOW",root.withdraw)
        root.lift()

    def _watch(self,variable,callback):
        self._traces.append((variable,variable.trace_add("write",callback)))

    def _release_traces(self,event):
        if event.widget is self.root:
            for variable,handle in self._traces:
                variable.trace_remove("write",handle)
            self._traces.clear()

    def _watch_edits(self):
        tracked = [*self.flags.values(),*self.keys,*self.other_correct_keys,self.correct_key,self.dismiss,self.undo_key,self.request_key,
                   self.auto_mode,self.selection_mode,self.device,self.model,*self.app_lists.values(),
                   *(var for var,_ in self.numbers.values())]
        self.revision = self.submitted_revision = 0
        for variable in tracked:
            self._watch(variable,self._changed)
        self.prompt.edit_modified(False)
        def changed_prompt(event):
            if self.prompt.edit_modified():
                self.prompt.edit_modified(False)
                self._changed()
        self.prompt.bind("<<Modified>>",changed_prompt)

    def _changed(self,*_):
        self.revision += 1
        self.status.set("有未应用的更改")

    def _resize_canvas(self,event):
        self.canvas.itemconfigure(self.panel,width=event.width)
        self._size_content()

    def _show_page(self, event=None):
        selected = self.nav.selection()
        if selected:
            for name, page in self.pages.items():
                if name == selected[0]:
                    page.grid(row=0,column=0,sticky="new")
                else:
                    page.grid_remove()
            self.canvas.yview_moveto(0)

    def _size_content(self, event=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        if self.content.winfo_reqheight() > self.canvas.winfo_height()+1:
            self.scroll.grid()
        else:
            self.scroll.grid_remove()

    def _wheel(self, event):
        if (event.widget == self.canvas or str(event.widget).startswith(str(self.content)+".")
                ) and self.scroll.winfo_ismapped() and not isinstance(event.widget,tk.Text):
            self.canvas.yview_scroll(-int(event.delta/120)*3, "units")

    def section(self, page, row, title):
        frame = ttk.Frame(page)
        frame.grid(row=row,column=0,sticky="ew",pady=(0,"8p"))
        frame.columnconfigure(1,weight=1)
        ttk.Label(frame,text=title,style="Section.TLabel").grid(row=0,column=0,columnspan=3,sticky="w",pady=(0,4))
        return frame

    def flag(self, frame, row, key, title):
        var = tk.BooleanVar(self.root,self.current[key])
        self.flags[key] = var
        ttk.Checkbutton(frame,text=title,variable=var).grid(row=row,column=0,columnspan=3,sticky="w",pady=2)
        return var

    def number(self, frame, row, key, title, step):
        _,lo,hi = NUMERIC[key]
        var = tk.StringVar(self.root,str(self.current[key]))
        self.numbers[key] = var,title
        ttk.Label(frame,text=title).grid(row=row,column=0,sticky="w",padx=(0,12),pady=3)
        ttk.Spinbox(frame,from_=lo,to=hi,increment=step,textvariable=var,width=9).grid(row=row,column=1,sticky="w")
        return var

    def _proof_page(self):
        page = self.pages["自动纠错"]
        self.proofread = self.flag(page,1,"proofread","上屏后自动检查错字与语法")
        self.proof_body = ttk.Frame(page)
        self.proof_body.grid(row=2,column=0,sticky="ew",pady=("7p",0))
        self.proof_body.columnconfigure(0,weight=1)
        mode = self.section(self.proof_body,0,"纠错模式")
        self.auto_mode = tk.StringVar(self.root, ITERATIVE if self.current["iterative_proof"] else self.current["proof_strategy"])
        self.last_traditional = self.current["proof_strategy"]
        choices = ttk.Frame(mode)
        choices.grid(row=1,column=0,columnspan=3,sticky="w")
        for col, name in enumerate((ITERATIVE,*STRATEGIES)):
            ttk.Radiobutton(choices,text=name,value=name,variable=self.auto_mode).grid(row=0,column=col,sticky="w",padx=(0,"6p"))
        self.mode_hint = tk.StringVar(self.root)
        ttk.Label(mode,textvariable=self.mode_hint,style="Hint.TLabel",wraplength=self.root.winfo_pixels("255p")).grid(
            row=2,column=0,columnspan=3,sticky="w",pady=(6,0))
        self.profile_hint = ttk.Label(mode,style="Hint.TLabel",wraplength=self.root.winfo_pixels("255p"))
        self.profile_hint.grid(row=3,column=0,columnspan=3,sticky="w",pady=3)
        self.prompt_frame = self.section(self.proof_body,1,"校对提示词")
        self.prompt = tk.Text(self.prompt_frame,height=4,width=24,wrap="char",font=self.body_font,
                              padx=8,pady=6,relief="solid",borderwidth=1,undo=True)
        self.prompt.grid(row=1,column=0,columnspan=3,sticky="ew")
        self.prompt.insert("1.0",self.current["iterative_prompt"] or DEFAULT_PROMPT)
        ttk.Button(self.prompt_frame,text="恢复默认提示词",command=self.restore_prompt).grid(row=2,column=0,sticky="w",pady=(4,0))
        self.flag(self.prompt_frame,3,"spelling_filter","按拼音和英文拼写筛选（可能漏报）")
        self.flag(self.prompt_frame,4,"near_sound","筛选时兼顾单字多音字和常见近音")
        timing=self.section(self.proof_body,2,"触发时间")
        self.proof_delay=self.number(timing,1,"proof_delay_ms","上屏等待（毫秒）",50)
        self.dwell_frame=ttk.Frame(timing)
        self.dwell_frame.grid(row=2,column=0,columnspan=3,sticky="w")
        self.proof_dwell=self.number(self.dwell_frame,0,"proof_dwell_ms","补查等待（毫秒）",50)
        self.protect_term_across_caret=self.flag(page,3,"protect_term_across_caret","光标在个人术语中间时也保护整词")
        self._watch(self.auto_mode,self._refresh_mode)
        self._watch(self.proofread,self._refresh_mode)
        self._refresh_mode()

    def _refresh_mode(self,*_):
        selected=self.auto_mode.get()
        if selected==ITERATIVE:
            self.prompt_frame.grid()
            self.dwell_frame.grid_remove()
        else:
            self.last_traditional=selected
            self.prompt_frame.grid_remove()
            self.dwell_frame.grid()
        profile = self.profile.get(selected)
        if profile and selected != ITERATIVE and self.profile_model == self.model.get():
            self.profile_hint.configure(text=(
                f"历史离线样例 · 首选 {profile['first']}/{profile['n']}，前三 {profile['hit']}/{profile['n']}，"
                f"正确句提示 {profile['false']}/{profile['clean']}，P95 {profile['p95_ms']:.0f} ms"))
            self.profile_hint.grid()
        else:
            self.profile_hint.grid_remove()
        self.mode_hint.set(DESCRIPTIONS[selected])
        if self.proofread.get():
            self.proof_body.grid()
        else:
            self.proof_body.grid_remove()

    def restore_prompt(self):
        self.prompt.delete("1.0","end")
        self.prompt.insert("1.0",DEFAULT_PROMPT)

    def _selection_page(self):
        page=self.pages["框选检查"]
        box=self.section(page,1,"选中文字后手动检查")
        self.selection_mode=tk.StringVar(self.root,self.current["selection_strategy"])
        hint=tk.StringVar(self.root)
        self.selection_hint=hint
        modes=(ITERATIVE,*STRATEGIES)
        for i, name in enumerate(modes,1):
            ttk.Radiobutton(box,text=name,value=name,variable=self.selection_mode).grid(row=i,column=0,sticky="w",pady=4)
        def update(*_):
            hint.set({ITERATIVE:"只查选中文字，每轮一处，最多三轮。可提前采用任一项。","快速":"一次生成局部修改建议。","平衡":"比较原句和备选修改。",
                      "充分复核":"扩大检查范围，并交换备选顺序再次比较。"}[self.selection_mode.get()])
        self._watch(self.selection_mode,update)
        update()
        ttk.Label(box,textvariable=hint,style="Hint.TLabel",wraplength=self.root.winfo_pixels("240p")).grid(row=len(modes)+1,column=0,columnspan=3,sticky="w",pady=(6,0))

    def _prediction_page(self):
        page=self.pages["续词方式"]
        box=self.section(page,1,"生成方式")
        for i,(key,title) in enumerate((("fast_prediction","句末快速续词，英文需要时延长生成"),
                                         ("infill_prediction","在句中结合光标前后文填空"),
                                         ("manual_gap","主动唤起句中填空时尝试短语补全"),
                                         ("caret_prediction","手动移入文字中间时显示续词"),
                                         ("punctuation","预测中英文标点")),1):
            self.flag(box,i,key,title)
        self.punctuation=self.flags["punctuation"]
        self.delay=self.number(self.section(page,2,"触发时间"),1,"delay_ms","续词等待（毫秒）",20)

    def _appearance_page(self):
        page=self.pages["候选栏"]
        box=self.section(page,1,"自动收起")
        self.auto_hide,self.hide_seconds={},{}
        for i,(group,title) in enumerate((("proof","纠错栏"),("prediction","AI 续词栏"))):
            row=i*2+1
            key=group+"_auto_hide"
            self.auto_hide[key]=self.flag(box,row,key,title+"自动收起")
            self.hide_seconds[group]=self.number(box,row+1,group+"_hide_seconds",title+"显示时长（秒）",1)
        ttk.Label(box,text="开启后设为 0 秒会跳过该栏的自动请求。",style="Hint.TLabel").grid(row=5,column=0,columnspan=3,sticky="w",pady=4)
        size=self.section(page,2,"窗口尺寸")
        self.cell_width=self.number(size,1,"cell_width","单项最小宽度",2)
        self.row_height=self.number(size,2,"row_height","每行高度",2)
        self.panel_width=self.number(size,3,"panel_width","整框最大宽度",20)
        presets=ttk.Frame(size)
        presets.grid(row=4,column=0,columnspan=3,sticky="w",pady=5)
        def choose(values):
            for key,value in zip(SIZE_FIELDS,values):
                self.numbers[key][0].set(str(value))
        for i,(title,values) in enumerate(SIZE_PRESETS.items()):
            ttk.Button(presets,text=title,command=lambda v=values:choose(v)).grid(row=0,column=i,padx=(0,4))
        self.probs=self.flag(page,3,"probabilities","在候选旁显示模型起始概率")

    def _keys_page(self):
        page=self.pages["快捷键"]
        box=self.section(page,1,"选择续词候选")
        grid=ttk.Frame(box)
        grid.grid(row=1,column=0,columnspan=3,sticky="w")
        self.keys=[]
        for i,value in enumerate(self.current["keys"]):
            var=tk.StringVar(self.root,value)
            self.keys.append(var)
            field=ttk.Frame(grid)
            field.grid(row=i//3,column=i%3,sticky="w",padx=(0,6),pady=3)
            ttk.Label(field,text=str(i+1)).pack(side="left",padx=(0,3))
            ttk.Combobox(field,textvariable=var,width=9,values=[f"Ctrl+{i+1}",f"Alt+{i+1}",f"F{i+8}"]).pack(side="left")
        ttk.Label(box,text="留空会隐藏该项并释放对应数字键。",style="Hint.TLabel").grid(row=2,column=0,columnspan=3,sticky="w")
        self.top_row=self.flag(box,3,"top_row","用主键盘上排 1–9 选择候选")
        keys=self.section(page,2,"纠错与收起")
        def key_entry(row,title,value):
            var=tk.StringVar(self.root,value)
            ttk.Label(keys,text=title).grid(row=row,column=0,sticky="w",padx=(0,12),pady=2)
            ttk.Entry(keys,textvariable=var,width=21).grid(row=row,column=1,sticky="w")
            return var
        self.correct_key=key_entry(1,"采用第一条纠错",self.current["correct_key"])
        self.other_correct_keys=[key_entry(i,title,v) for i,(title,v) in enumerate(zip(
            ("采用第二条纠错","采用第三条纠错"),self.current["other_correct_keys"]),2)]
        self.undo_key=key_entry(4,"撤销上次纠错",self.current["undo_key"])
        self.dismiss=key_entry(5,"收起候选",self.current["dismiss"])
        self.request_key=key_entry(6,"唤起建议／兼容手动工具（留空关闭）",self.current["request_key"])
        ttk.Label(keys,text="例如 Ctrl++、Alt+-、Ctrl+.、Num+。鼠标可填 中键、侧键1、侧键2，可加修饰键。单独绑定符号时，快捷键生效期间会占用该符号。",
                  wraplength=self.root.winfo_pixels("240p"),style="Hint.TLabel").grid(row=7,column=0,columnspan=3,sticky="w",pady=4)

    def _apps_page(self):
        page=self.pages["按应用"]
        ttk.Label(page,text="填写要停用对应功能的程序文件名，多个用逗号分隔。",style="Hint.TLabel",
                  wraplength=self.root.winfo_pixels("250p")).grid(row=1,column=0,sticky="w",pady=(0,8))
        self.app_lists={}
        for i,(key,title) in enumerate(APP_LISTS.items(),2):
            box=self.section(page,i,"停用"+title)
            var=tk.StringVar(self.root,", ".join(self.current[key]))
            self.app_lists[key]=var
            ttk.Entry(box,textvariable=var,width=30).grid(row=1,column=0,columnspan=3,sticky="ew")

    def _model_page(self):
        page=self.pages["本地模型"]
        box=self.section(page,1,"GGUF 文件")
        options=list(dict.fromkeys([self.model.get(),*(str(p) for p in installed_models())]))
        ttk.Combobox(box,textvariable=self.model,values=options,width=28).grid(row=1,column=0,columnspan=3,sticky="ew")
        actions=ttk.Frame(box)
        actions.grid(row=2,column=0,columnspan=3,sticky="w",pady=(6,0))
        def browse():
            path=filedialog.askopenfilename(parent=self.root,filetypes=[("GGUF 模型","*.gguf")])
            if path:self.model.set(path)
        ttk.Button(actions,text="浏览…",command=browse).pack(side="left",padx=(0,4))
        ttk.Button(actions,text="下载模型…",command=self.open_download).pack(side="left")
        try:
            available=devices()
        except (OSError,RuntimeError):
            available=[]
        self.devices={"CPU":"CPU",**{f"{key} · {desc.split(' (')[0]}":key for key,desc in available}}
        active=self.current["device"]
        if active not in self.devices.values():
            self.devices[active]=active
        self.device=tk.StringVar(self.root,next(n for n,v in self.devices.items() if v==active))
        box=self.section(page,2,"推理设备")
        ttk.Combobox(box,textvariable=self.device,values=list(self.devices),state="readonly",width=22).grid(
            row=1,column=0,columnspan=3,sticky="ew")
        box=self.section(page,3,"提示缓存")
        self.number(box,1,"prompt_cache_mb","缓存上限（MB）",64)
        ttk.Label(box,text="填 0 关闭。应用后会重新加载模型。",style="Hint.TLabel").grid(
            row=2,column=0,columnspan=3,sticky="w",pady=(3,0))
        box=self.section(page,4,"已应用的模型状态")
        ttk.Label(box,textvariable=self.runtime,wraplength=self.root.winfo_pixels("255p"),style="Hint.TLabel").grid(
            row=1,column=0,columnspan=3,sticky="ew")

    def open_download(self):
        from .download_ui import DownloadWindow
        if self.download_dialog and self.download_dialog.window.winfo_exists():
            self.download_dialog.window.lift()
            return
        def select(path):
            self.model.set(path)
            self.status.set("模型已下载，点击「应用」加载。")
        self.download_dialog=DownloadWindow(self.root,select)

    def submit(self):
        error_page="快捷键"
        try:
            keys=[v.get().strip() for v in self.keys]
            correct=self.correct_key.get().strip()
            dismiss=self.dismiss.get().strip()
            other=[v.get().strip() for v in self.other_correct_keys]
            undo=self.undo_key.get().strip()
            request=self.request_key.get().strip()
            chords=[parse_key(v) for v in [*keys,*other,undo,request] if v]
            chords.extend([parse_key(correct),parse_key(dismiss)])
            if len(set(chords))!=len(chords):
                raise ValueError("各候选、纠错、撤销和收起快捷键必须不同")
            error_page="本地模型"
            model=Path(self.model.get()).expanduser()
            values={}
            for name,(var,title) in self.numbers.items():
                error_page={"delay_ms":"续词方式","proof_delay_ms":"自动纠错","proof_dwell_ms":"自动纠错",
                            "prompt_cache_mb":"本地模型"}.get(name,"候选栏")
                _,lo,hi=NUMERIC[name]
                raw=var.get().strip()
                if not raw.isascii() or not raw.isdecimal() or not lo<=int(raw)<=hi:
                    raise ValueError(f"{title}请输入 {lo}–{hi} 的整数")
                values[name]=int(raw)
            error_page="自动纠错"
            prompt=self.prompt.get("1.0","end-1c").strip()
            if len(prompt)>512:
                raise ValueError("逐轮纠错提示词最多 512 个字符")
            settings=dict(self.current,**values)
            settings.update({k:v.get() for k,v in self.flags.items()})
            error_page="按应用"
            settings.update({k:app_names(re.split("[,，;；]",v.get())) for k,v in self.app_lists.items()})
            settings.update(keys=keys,correct_key=correct,dismiss=dismiss,other_correct_keys=other,undo_key=undo,request_key=request,
                            model=str(model.resolve()),device=self.devices[self.device.get()],
                            iterative_prompt=prompt if prompt!=DEFAULT_PROMPT else "",
                            iterative_proof=self.auto_mode.get()==ITERATIVE,proof_strategy=self.last_traditional,
                            selection_strategy=self.selection_mode.get())
            error_page="本地模型"
            if self.model.get()==self.current["model"]:
                settings["model"]=self.current["model"]
            if any(settings[k]!=self.current[k] for k in ("model","device","prompt_cache_mb")):
                if not model.is_file() or model.suffix.lower()!=".gguf":
                    raise ValueError("请选择存在的 GGUF 文件")
            self.submitted_revision=self.revision
            self.button.state(["disabled"])
            self.status.set("正在应用…")
            self.apply(settings)
        except (KeyError,OSError,ValueError) as err:
            self.nav.selection_set(error_page)
            self._show_page()
            self.button.state(["!disabled"])
            messagebox.showerror("无法应用",str(err),parent=self.root)

    def finished(self,status,applied=False):
        if applied:
            self.runtime.set(status)
            self._refresh_mode()
        if applied:
            self.status.set("设置已应用" if self.revision==self.submitted_revision else "有未应用的更改")
        else:
            self.status.set(status)
        self.button.state(["!disabled"])
