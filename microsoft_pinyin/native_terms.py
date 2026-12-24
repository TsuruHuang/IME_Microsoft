"""User-initiated synchronization through the Windows Pinyin Settings page."""
import os
import re
import time
from ctypes import wintypes

import comtypes
import win32gui
import win32api
import win32con
from .desktop import uia, CreateObject

PREFIX="SystemSettings_Language_CHSPinyinIME_EUDP"
LIST=PREFIX+"CollectionSetting_ListView"
DESC=PREFIX+"ProfileId_DescriptionTextBlock"
ADD=PREFIX+"AddSettingId_ButtonAdd"
CODE=PREFIX+"CollectionSetting_TextBoxAbbrev"
PHRASE=PREFIX+"CollectionSetting_TextBoxPhrase"
SLOT="EUDPPositionComboBox_ComboBox"
DELETE=PREFIX+"DeleteSettingId_ButtonDelete"
URI="ms-settings:regionlanguage-chsime-pinyin-udp"


def wait_for(read,description,seconds=3):
    until=time.monotonic()+seconds
    while time.monotonic()<until:
        try:
            value=read()
            if value: return value
        except (OSError,comtypes.COMError):
            pass
        time.sleep(.06)
    raise RuntimeError("系统设置未就绪："+description)


def pattern(element,name):
    return element.GetCurrentPattern(getattr(uia,"UIA_"+name+"PatternId")).QueryInterface(
        getattr(uia,"IUIAutomation"+name+"Pattern"))


class NativePhrases:
    def __init__(self):
        self.api=CreateObject(uia.CUIAutomation8,interface=uia.IUIAutomation)
        os.startfile(URI)
        def find_page():
            for title in ("设置","Settings"):
                for cls in ("ApplicationFrameWindow","WinUIDesktopWin32WindowClass"):
                    h=win32gui.FindWindow(cls,title)
                    if h:
                        page=self.api.ElementFromHandle(h)
                        if self.find(LIST,page) and self.find(ADD,page): return page
        self.page=wait_for(find_page,"微软拼音自定义短语",8)

    def find(self,aid,root=None):
        return (root if root is not None else self.page).FindFirst(4,self.api.CreatePropertyCondition(
            uia.UIA_AutomationIdPropertyId,aid))

    def invoke(self,aid,root=None):
        el=wait_for(lambda:self.find(aid,root),aid)
        if not el.CurrentIsEnabled: raise ValueError("Windows 未允许这项操作："+aid)
        pattern(el,"Invoke").Invoke()

    def scan(self,target=None):
        listing=wait_for(lambda:self.find(LIST),"短语列表")
        scroll=None
        if listing.GetCurrentPattern(uia.UIA_ScrollPatternId):
            scroll=pattern(listing,"Scroll")
            if not scroll.CurrentVerticallyScrollable: scroll=None
        if scroll: scroll.SetScrollPercent(-1,0); time.sleep(.08)
        entries=set()
        while True:
            nodes=listing.FindAll(4,self.api.CreatePropertyCondition(uia.UIA_AutomationIdPropertyId,DESC))
            if not nodes.Length and listing.FindFirst(4,self.api.CreatePropertyCondition(uia.UIA_ControlTypePropertyId,50007)):
                raise ValueError("系统列表含有无法读取的词条，已停止同步")
            for i in range(nodes.Length):
                node=nodes.GetElement(i)
                m=re.fullmatch(r"(?:拼音|Pinyin)\s*[:：]\s*(.+?)\s+(?:位置|Position)\s*[:：]\s*(\d+)\s+(?:短语|Phrase)\s*[:：]\s*(.+)",node.CurrentName,re.I)
                if not m: raise ValueError("无法识别系统词条格式，已停止同步")
                key=m[1].lower(),int(m[2]),m[3]
                entries.add(key)
                if key==target: return node
            if not scroll or scroll.CurrentVerticalScrollPercent>=99.99: break
            last=scroll.CurrentVerticalScrollPercent
            scroll.Scroll(2,3)  # horizontal NoAmount, vertical LargeIncrement
            wait_for(lambda:scroll.CurrentVerticalScrollPercent>last,"翻页")
        return entries if target is None else None

    def add(self,key):
        code,slot,word=key
        if not re.fullmatch("[a-z]{1,32}",code) or not 1<=slot<=9:
            raise ValueError("触发码限 1–32 个小写字母，位置限 1–9")
        existing=self.scan()
        if key in existing: return False
        if any(c==code and (s==slot or w==word) for c,s,w in existing):
            raise ValueError("已有相同触发码和位置，或该词已在其他位置")
        self.invoke(ADD)
        try:
            for aid,value in ((CODE,code),(PHRASE,word)):
                pattern(wait_for(lambda:self.find(aid),aid),"Value").SetValue(value)
            box=wait_for(lambda:self.find(SLOT),"候选位置")
            pattern(box,"ExpandCollapse").Expand()
            def option():
                matches=self.page.FindAll(4,self.api.CreatePropertyCondition(uia.UIA_ControlTypePropertyId,50007))
                return next((x for i in range(matches.Length) if (x:=matches.GetElement(i)).CurrentName==str(slot)),None)
            pattern(wait_for(option,"位置 "+str(slot)),"SelectionItem").Select()
            button=wait_for(lambda:self.find("PrimaryButton"),"添加确认")
            if (pattern(self.find(CODE),"Value").CurrentValue!=code
                    or pattern(self.find(PHRASE),"Value").CurrentValue!=word):
                raise ValueError("系统对话框的触发码或短语已变化，已取消这项同步")
            if button.CurrentName not in ("添加","Add") or not button.CurrentIsEnabled:
                raise ValueError("系统未接受这组短语和触发码")
            pattern(button,"Invoke").Invoke()
            wait_for(lambda:not self.find(CODE),"关闭添加对话框")
            wait_for(lambda:key in self.scan(),"回读新增词条")
        except Exception:
            if self.find(CODE) and self.find("CloseButton"): self.invoke("CloseButton")
            raise
        return True

    def remove(self,key):
        node=self.scan(target=key)
        if not node: return
        row=node
        while row and row.CurrentControlType!=50007:
            row=self.api.ControlViewWalker.GetParentElement(row)
        if not row: raise ValueError("找不到此词条的系统行")
        # On Windows 11 26100 a UIA Select alone expands the row but does
        # not initialize the Settings handler's internal deletion target.
        hwnd=self.page.CurrentNativeWindowHandle
        win32gui.ShowWindow(hwnd,win32con.SW_RESTORE)
        win32gui.SetForegroundWindow(hwnd)
        if row.GetCurrentPattern(uia.UIA_ScrollItemPatternId):
            pattern(row,"ScrollItem").ScrollIntoView()
        def click(element):
            def point():
                box=element.CurrentBoundingRectangle
                pos=((box.left+box.right)//2,(box.top+box.bottom)//2)
                hit=self.api.ElementFromPoint(wintypes.POINT(*pos))
                if (hit and self.api.CompareElements(hit,element) and win32gui.GetForegroundWindow()==hwnd
                        and win32gui.GetAncestor(win32gui.WindowFromPoint(pos),2)==hwnd):
                    return pos
            pos=wait_for(point,"核对此词条的点击位置")
            cursor=win32api.GetCursorPos()
            try:
                win32api.SetCursorPos(pos)
                if point()!=pos: raise ValueError("设置窗口位置已改变")
                win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN,0,0)
                win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP,0,0)
            finally:
                if win32api.GetCursorPos()==pos: win32api.SetCursorPos(cursor)
        click(node)
        time.sleep(.2)
        if not self.find(DELETE,row):
            click(node)
        click(wait_for(lambda:self.find(DELETE,row),"此词条的删除按钮"))
        # Some Windows builds remove immediately; others show a confirmation.
        def confirmation_or_done():
            button=self.find("PrimaryButton")
            if button and button.CurrentName in ("删除","Delete","Remove"): return button
            return key not in self.scan()
        result=wait_for(confirmation_or_done,"核对删除操作")
        if result is not True: pattern(result,"Invoke").Invoke()
        wait_for(lambda:key not in self.scan(),"回读删除结果")
