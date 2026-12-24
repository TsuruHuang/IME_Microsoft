"""Optional middle/side-button chords. Only a matched click in its owner window is consumed."""
import ctypes as C
from ctypes import wintypes as W
import itertools
import threading

import pywintypes
import win32api
import win32con
import win32gui

MOUSE_ACTION = win32con.WM_APP + 7
_user32=C.WinDLL("user32",use_last_error=True)
_callback=C.WINFUNCTYPE(C.c_ssize_t,C.c_int,W.WPARAM,W.LPARAM)
_user32.SetWindowsHookExW.argtypes=(C.c_int,_callback,W.HINSTANCE,W.DWORD)
_user32.SetWindowsHookExW.restype=W.HANDLE
_user32.CallNextHookEx.argtypes=(W.HANDLE,C.c_int,W.WPARAM,W.LPARAM)
_user32.CallNextHookEx.restype=C.c_ssize_t
_user32.UnhookWindowsHookEx.argtypes=(W.HANDLE,)


class MouseEvent(C.Structure):
    _fields_=[("point",W.POINT),("data",W.DWORD),("flags",W.DWORD),
              ("time",W.DWORD),("extra",C.c_size_t)]


class MouseShortcuts:
    def __init__(self,window):
        self.window=window
        self.bindings={}
        self.tokens=itertools.count(1)
        self.thread=None
        self.thread_id=None
        self.ready=threading.Event()
        self.hook=None

    def bind(self,action,mods,vk,owner):
        if self.thread is None or not self.thread.is_alive():
            self.ready.clear()
            self.thread=threading.Thread(target=self.listen,daemon=True,name="Mouse shortcuts")
            self.thread.start()
        self.ready.wait(1)
        if not self.hook:
            raise pywintypes.error(1,"SetWindowsHookExW","鼠标快捷键无法启用")
        self.bindings[action]=(mods,vk,owner,next(self.tokens))

    def unbind(self,action):
        return self.bindings.pop(action,None) is not None

    def is_current(self,action,token):
        binding=self.bindings.get(action)
        return bool(binding and binding[3]==token and binding[2]==win32gui.GetForegroundWindow())

    def listen(self):
        held=set()
        @_callback
        def handle(code,msg,raw):
            if code==0 and msg in (0x207,0x208,0x20B,0x20C):
                try:
                    event=C.cast(raw,C.POINTER(MouseEvent)).contents
                    vk=4 if msg in (0x207,0x208) else 4+(event.data>>16)
                    if msg in (0x208,0x20C):
                        if vk in held:
                            held.remove(vk)
                            return 1
                    else:
                        owner=win32gui.GetForegroundWindow()
                        mods=sum(bit for bit,keys in ((1,(18,)),(2,(17,)),(4,(16,)),(8,(91,92)))
                                 if any(win32api.GetAsyncKeyState(key)&0x8000 for key in keys))
                        for action,(mask,button,window,token) in self.bindings.copy().items():
                            if (mask,button,window)!=(mods,vk,owner):
                                continue
                            target=win32gui.WindowFromPoint((event.point.x,event.point.y))
                            if target and win32gui.GetAncestor(target,2)==owner:
                                win32gui.PostMessage(self.window,MOUSE_ACTION,action,token)
                                held.add(vk)
                                return 1
                except (OSError,pywintypes.error):
                    pass
            return _user32.CallNextHookEx(None,code,msg,raw)

        self.thread_id=win32api.GetCurrentThreadId()
        win32gui.PumpWaitingMessages()
        self.hook=_user32.SetWindowsHookExW(14,handle,win32api.GetModuleHandle(None),0)
        self.ready.set()
        if self.hook:
            try:
                win32gui.PumpMessages()
            finally:
                _user32.UnhookWindowsHookEx(self.hook)
                self.hook=None

    def close(self):
        self.bindings.clear()
        if self.thread and self.thread.is_alive():
            win32api.PostThreadMessage(self.thread_id,win32con.WM_QUIT,0,0)
            self.thread.join(1)
