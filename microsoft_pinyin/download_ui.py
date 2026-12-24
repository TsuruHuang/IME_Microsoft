"""Model acquisition dialog. Network access and hashing stay off the Tk thread."""
import threading
import tkinter as tk
from tkinter import ttk

from .model_download import DEFAULT_URL, download


class DownloadWindow:
    def __init__(self, parent, selected):
        self.window = window = tk.Toplevel(parent)
        window.title("下载本地模型")
        window.transient(parent)
        frame = ttk.Frame(window, padding=12)
        frame.grid()
        self.url = tk.StringVar(master=window, value=DEFAULT_URL)
        self.checksum = tk.StringVar(master=window)
        self.status = tk.StringVar(master=window, value="默认 Qwen3.5-2B 约 1.28 GB，也可粘贴其他 GGUF 文件直链。")
        ttk.Label(frame,text="模型下载地址").grid(row=0,column=0,sticky="w")
        ttk.Entry(frame,textvariable=self.url,width=66).grid(row=1,column=0,columnspan=2)
        ttk.Label(frame,text="SHA-256（自定义模型可选）").grid(row=2,column=0,sticky="w")
        ttk.Entry(frame,textvariable=self.checksum,width=66).grid(row=3,column=0,columnspan=2)
        ttk.Label(frame,textvariable=self.status,wraplength=450).grid(row=4,column=0,columnspan=2,sticky="w",pady=8)
        self.button=ttk.Button(frame,text="下载",command=self.start)
        self.button.grid(row=5,column=0,sticky="e")
        ttk.Button(frame,text="关闭",command=window.destroy).grid(row=5,column=1,sticky="e")
        self.cancel = threading.Event()
        self.selected = selected
        self.thread = None
        window.bind("<Destroy>",lambda event:self.cancel.set() if event.widget == window else None)

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        url, checksum = self.url.get(), self.checksum.get()
        self.result = None
        self.received = (0,0)
        self.status.set("正在连接…")
        self.button.state(["disabled"])
        def progress(size,total):
            self.received = size,total
        def work():
            try:
                self.result = download(url,self.cancel,progress,checksum=checksum)
            except Exception as error:
                self.result = error
        self.thread=threading.Thread(target=work,name="GGUF download")
        self.thread.start()
        self.window.after(100,self.poll)

    def poll(self):
        if self.thread.is_alive():
            size,total = self.received
            if size:
                suffix = f" / {total/1e6:.0f} MB" if total else ""
                self.status.set(f"已下载 {size/1e6:.0f} MB{suffix}")
            self.window.after(150,self.poll)
        elif isinstance(self.result, Exception):
            self.status.set(f"下载失败 · {self.result}")
            self.button.state(["!disabled"])
        else:
            self.selected(str(self.result))
            self.window.destroy()
