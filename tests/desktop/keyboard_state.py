from contextlib import contextmanager
import time

import win32api as api
import win32con as k


@contextmanager
def lowercase_keyboard():
    restore = bool(api.GetKeyState(k.VK_CAPITAL) & 1)
    def toggle():
        api.keybd_event(k.VK_CAPITAL,0,0,0)
        api.keybd_event(k.VK_CAPITAL,0,k.KEYEVENTF_KEYUP,0)
        time.sleep(.08)
    if restore: toggle()
    try: yield
    finally:
        if bool(api.GetKeyState(k.VK_CAPITAL)&1) != restore: toggle()



def scan_key(code):
    # Send make/break by physical position. Tests check the target focus first.
    import ctypes
    from microsoft_pinyin.desktop import Input,Event,Keyboard,user32
    events=(Input*2)(*(Input(1,Event(keyboard=Keyboard(0,code,flag,0,0))) for flag in (8,10)))
    assert user32.SendInput(2,events,ctypes.sizeof(Input)) == 2
