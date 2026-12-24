"""DPI-aware, nonactivating Windows candidate row."""
import ctypes as C
from dataclasses import dataclass
import winreg

import win32api as api
import win32con as k
import win32gui as gui


def rgb(r,g,b):
    return r | (g << 8) | (b << 16)


def theme():
    high = (C.c_uint * 4)()
    high[0] = C.sizeof(high)
    C.windll.user32.SystemParametersInfoW(0x42, high[0], high, 0)
    if high[1] & 1:
        return tuple(gui.GetSysColor(i) for i in (5,15,8,8,13,6))
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            dark = not winreg.QueryValueEx(key,"AppsUseLightTheme")[0]
    except OSError:
        dark = False
    color = C.c_uint()
    opaque = C.c_int()
    C.windll.dwmapi.DwmGetColorizationColor(C.byref(color), C.byref(opaque))
    accent = rgb((color.value>>16)&255,(color.value>>8)&255,color.value&255)
    if dark:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r"Software\Microsoft\Windows\CurrentVersion\Explorer\Accent") as key:
                palette = winreg.QueryValueEx(key,"AccentPalette")[0]
                if isinstance(palette,bytes) and len(palette)>=8:
                    accent = rgb(*palette[4:7])
        except OSError:
            pass
        return rgb(44,44,44),rgb(56,56,56),rgb(255,255,255),rgb(207,207,207),accent,rgb(36,36,36)
    return rgb(250,250,250),rgb(236,239,242),rgb(28,28,28),rgb(89,89,89),accent,rgb(205,205,205)


def font(height, face):
    spec = gui.LOGFONT()
    spec.lfHeight = -height
    spec.lfFaceName = face
    spec.lfQuality = 5
    return gui.CreateFontIndirect(spec)


def monitor_metrics(x,y):
    monitor = api.MonitorFromPoint((x,y),2)
    dx,dy = C.c_uint(96),C.c_uint(96)
    C.windll.shcore.GetDpiForMonitor(int(monitor),0,C.byref(dx),C.byref(dy))
    return dx.value,api.GetMonitorInfo(monitor)["Work"]


def item_key(item):
    return item.kind, item.prefix, item.insert, getattr(item, "trailing", "")


@dataclass
class RowTimer:
    """Keep an expired row closed until its logical choices or notice change."""
    content: tuple = ()
    deadline: float | None = None
    expired: bool = False

    def update(self, content, seconds, now):
        if content != self.content:
            self.content = content
            self.expired = False
            self.deadline = now + seconds if content and seconds is not None else None
        self.expire(now)

    def expire(self, now):
        if self.deadline is None or now < self.deadline:
            return False
        self.deadline = None
        self.expired = True
        return True


def row_tops(y, caret_height, top, bottom, height, gap, count):
    """Grow away from the caret. Keep earlier rows fixed when the nearer edge fills up."""
    below = y + caret_height + gap + 1
    above = y - gap - height - 1
    downward = bottom - below >= 2 * height + 1 or bottom - below >= y - top
    first = max(top + 1, min(below if downward else above, bottom - height - 1))
    step = height if downward else -height
    room = (bottom - 1 - first - height if downward else first - top - 1) // height
    return [first + (i if i <= room else room - i) * step for i in range(count)]


class CandidatePanel:
    def __init__(self, hwnd, settings):
        self.hwnd = hwnd
        self.settings = settings
        self.cells = []
        self.fonts = []
        self.dpi = 0
        self.hover = -1
        self.placement = None
        self.slots = {}
        self.notice = ""
        self.colors = theme()
        # DWMWCP_ROUND and DWMWA_BORDER_COLOR on Windows 11.
        C.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, C.byref(C.c_int(2)), 4)

    def scale(self, n):
        return max(1,(n*self.dpi+48)//96)

    def slot(self, candidate, width, available, inset, gap):
        key = item_key(candidate)
        if key not in self.slots:
            group = candidate.kind == "纠错"
            last = next((s for s in reversed(self.slots.values()) if s[0] == group), None)
            if last and last[3] + gap + width + inset <= available:
                row, start = last[1], last[3] + gap
            else:
                row = max((s[1] for s in self.slots.values()), default=-1) + 1
                start = inset
            self.slots[key] = group, row, start, start + width
        return self.slots[key][1:]

    def layout(self, state, candidates, labels, probs, preview="", page=0, notice=""):
        if not candidates and not notice:
            self.cells.clear()
            self.slots.clear()
            self.placement = None
            self.notice = ""
            gui.ShowWindow(self.hwnd,k.SW_HIDE)
            return
        x,y,_,caret_height = state.rect
        dpi,(left,top,right,bottom) = monitor_metrics(x,y)
        if self.dpi != dpi or not self.fonts:
            self.close()
            self.dpi = dpi
            self.fonts = [font(self.scale(16),"Microsoft YaHei UI"),font(self.scale(12),"Segoe UI"),
                          font(self.scale(16),"Segoe UI"),font(self.scale(15),"Microsoft YaHei UI")]
        self.colors = theme()
        border = C.c_uint(self.colors[-1])
        C.windll.dwmapi.DwmSetWindowAttribute(self.hwnd,34,C.byref(border),4)
        dc = gui.GetDC(self.hwnd)
        original = gui.SelectObject(dc,self.fonts[0])
        self.cells = []
        action = bool(candidates and candidates[0].kind=="选区")
        self.word_font = self.fonts[0 if action else 3]
        pad,gap = self.scale(10),self.scale(4)
        inset = self.scale(5)
        pos = inset
        available = right-left if action else min(right-left,self.scale(self.settings["panel_width"]))
        if not action:
            # Leave room for a readable correction near the right screen edge, then
            # wrap later arrivals at this same origin instead of sliding older items.
            x = max(left, min(x, right - min(available, self.scale(240))))
            available = min(available, right - x)
        placement = (state.rect, dpi, left, top, right, bottom, available, action)
        if placement != self.placement:
            self.slots.clear()
            self.placement = placement
        self.notice = notice
        row = 0
        max_width = 0
        self.row_height = self.scale(40 if action else self.settings["row_height"])
        try:
            self.preview_lines = []
            self.pages = 1
            preview_height = 0
            if preview:
                limit=min(self.scale(510),right-left-2*pad-self.scale(12))
                gui.SelectObject(dc,self.fonts[0])
                lines=[]
                rest=preview
                while rest:
                    lo,hi=1,len(rest)
                    while lo<hi:
                        mid=(lo+hi+1)//2
                        if gui.GetTextExtentPoint32(dc,rest[:mid])[0]<=limit: lo=mid
                        else: hi=mid-1
                    split=lo
                    if split<len(rest) and rest[split-1].isascii() and rest[split].isalpha():
                        space=rest.rfind(" ",0,split)
                        if space>split//2: split=space+1
                    lines.append(rest[:split])
                    rest=rest[split:]
                self.pages=(len(lines)+4)//5
                page=max(0,min(page,self.pages-1))
                visible=lines[page*5:page*5+5]
                self.preview_lines=[(f"预览  {page+1}/{self.pages}",self.fonts[1]),*((line,self.fonts[0]) for line in visible)]
                preview_height=self.scale(10)+len(self.preview_lines)*self.scale(24)
                max_width=max(gui.GetTextExtentPoint32(dc,line)[0] for line in visible)+2*pad
            for i,candidate in enumerate(candidates):
                if candidate.kind=="选区" and candidate.insert=="下一页" and page+1>=self.pages:
                    continue
                hint = labels[i]
                number = hint.isdecimal()
                gui.SelectObject(dc,self.fonts[2 if number else 1])
                note = f"{candidate.probability:.0%}" if probs and candidate.probability is not None else ""
                hint_w = gui.GetTextExtentPoint32(dc,hint)[0]
                gui.SelectObject(dc,self.fonts[1])
                note_w = gui.GetTextExtentPoint32(dc,note)[0] if note else 0
                gui.SelectObject(dc,self.word_font)
                text_w = gui.GetTextExtentPoint32(dc,candidate.label)[0]
                word_offset = pad+hint_w+(gap if hint else 0)
                note_space = gap+note_w if note else 0
                width = word_offset+text_w+pad+note_space
                if not action and candidate.kind!="纠错":
                    width=max(width,self.scale(self.settings["cell_width"]))
                width=min(width,available-2*inset)
                if action:
                    if pos>inset and pos+width+inset>available:
                        row += 1
                        pos=inset
                    end = pos+width
                else:
                    row, pos, end = self.slot(candidate, width, available, inset, gap)
                word_x=pos+word_offset
                note_x=min(word_x+text_w+gap,end-pad-note_w)
                self.cells.append((pos,end,1+preview_height+row*self.row_height,(pos+pad,hint),(word_x,candidate.label),(note_x,note)))
                max_width=max(max_width,end)
                pos = end+self.scale(4)
            if notice:
                if None not in self.slots:
                    # A late word must not appear underneath a reader pointing at the notice.
                    notice_row = max((s[1] for s in self.slots.values()), default=-1) + 1
                    self.slots[None] = None, notice_row, inset, inset
                gui.SelectObject(dc,self.word_font)
                notice_width = gui.GetTextExtentPoint32(dc,notice)[0] + 2 * pad
                max_width = max(max_width, min(available - inset, inset + notice_width))
        finally:
            gui.SelectObject(dc,original)
            gui.ReleaseDC(self.hwnd,dc)
        width = max_width + inset
        if action:
            height = preview_height + (row + 1) * self.row_height + 2
            x = max(left, min(x, right - width))
            below = y + caret_height + self.scale(4)
            y = max(top, y - height - self.scale(4)) if below + height > bottom else below
            y = max(top, min(y, bottom-height))
        else:
            lines = [cell[2] // self.row_height for cell in self.cells]
            occupied = lines + ([self.slots[None][1]] if notice else [])
            tops = row_tops(y, caret_height, top, bottom, self.row_height, self.scale(4), max(occupied)+1)
            y = min(tops[i] for i in occupied) - 1
            height = max(tops[i] for i in occupied) + self.row_height + 1 - y
            self.cells = [(a,b,tops[line]-y,*rest) for (a,b,_,*rest),line in zip(self.cells,lines)]
            if notice:
                notice_top = tops[self.slots[None][1]] - y
                self.notice_rect = (inset + pad, notice_top, width - inset, notice_top + self.row_height)
        gui.SetWindowPos(self.hwnd,k.HWND_TOPMOST,x,y,width,height,k.SWP_NOACTIVATE|k.SWP_SHOWWINDOW)
        gui.InvalidateRect(self.hwnd,None,False)

    def hit(self, x, y):
        return next((i for i,(start,end,top,*_) in enumerate(self.cells) if start<=x<end and top<=y<top+self.row_height),-1)

    def paint(self):
        dc,paint = gui.BeginPaint(self.hwnd)
        mem = bitmap = old_bitmap = None
        try:
            if (not self.cells and not self.notice) or not self.fonts:
                return
            _,_,w,h = gui.GetClientRect(self.hwnd)
            mem=gui.CreateCompatibleDC(dc)
            bitmap=gui.CreateCompatibleBitmap(dc,w,h)
            old_bitmap=gui.SelectObject(mem,bitmap)
            bg,selected,fg,muted,accent,edge=self.colors
            def box(rect,color,radius=0):
                brush=gui.CreateSolidBrush(color)
                try:
                    if radius:
                        previous=gui.SelectObject(mem,brush)
                        pen=gui.SelectObject(mem,gui.GetStockObject(k.NULL_PEN))
                        gui.RoundRect(mem,*rect,radius,radius)
                        gui.SelectObject(mem,pen)
                        gui.SelectObject(mem,previous)
                    else:
                        gui.FillRect(mem,rect,brush)
                finally:
                    gui.DeleteObject(brush)
            box((0,0,w,h),bg)
            gui.SetBkMode(mem,k.TRANSPARENT)
            if self.notice:
                gui.SelectObject(mem,self.word_font)
                gui.SetTextColor(mem,muted)
                gui.DrawText(mem,self.notice,-1,self.notice_rect,k.DT_LEFT|k.DT_SINGLELINE|k.DT_VCENTER|k.DT_NOPREFIX|k.DT_END_ELLIPSIS)
            for i,(line,ft) in enumerate(self.preview_lines):
                gui.SelectObject(mem,ft)
                gui.SetTextColor(mem,muted if i==0 else fg)
                top=self.scale(6)+i*self.scale(24)
                gui.DrawText(mem,line,-1,(self.scale(10),top,w-self.scale(5),top+self.scale(24)),k.DT_LEFT|k.DT_VCENTER|k.DT_SINGLELINE|k.DT_NOPREFIX)
            for i,(start,end,top,hint,word,note) in enumerate(self.cells):
                bottom=top+self.row_height
                center=(top+bottom)//2
                if i == (self.hover if self.hover>=0 else 0):
                    box((start,top+self.scale(5)-1,end,bottom-self.scale(5)+1),selected,self.scale(8))
                    box((start,center-self.scale(8),start+self.scale(3),center+self.scale(8)),accent,self.scale(3))
                hint_font = self.fonts[2 if hint[1].isdecimal() else 1]
                word_end = note[0]-self.scale(4) if note[1] else end-self.scale(5)
                for (x,text),ft,color,limit in ((hint,hint_font,muted,word[0]),(word,self.word_font,fg,word_end),(note,self.fonts[1],muted,end)):
                    if text and x<limit:
                        gui.SelectObject(mem,ft)
                        gui.SetTextColor(mem,color)
                        gui.DrawText(mem,text,-1,(x,top,limit,bottom),k.DT_LEFT|k.DT_SINGLELINE|k.DT_VCENTER|k.DT_NOPREFIX|k.DT_END_ELLIPSIS)
            gui.BitBlt(dc,0,0,w,h,mem,0,0,k.SRCCOPY)
        finally:
            if old_bitmap: gui.SelectObject(mem,old_bitmap)
            if mem: gui.DeleteDC(mem)
            if bitmap: gui.DeleteObject(bitmap)
            gui.EndPaint(self.hwnd,paint)

    def close(self):
        for ft in self.fonts:
            gui.DeleteObject(ft)
        self.fonts=[]

