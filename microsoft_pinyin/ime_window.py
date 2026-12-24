"""Observe the Windows IME candidate UI, including hosted popups outside EnumWindows."""
import ctypes
from ctypes import wintypes

import comtypes
import pywintypes
import win32con
import win32gui

from .desktop import uia


class NativeCandidates:
    def __init__(self, automation):
        self.automation = automation
        self.shown = 0
        self.condition = automation.CreateOrCondition(*[
            automation.CreatePropertyCondition(uia.UIA_AutomationIdPropertyId, name)
            for name in ("IME_Candidate_Window", "IME_Prediction_Window")
        ])

    def find(self):
        # Modern Microsoft Pinyin hosts its island inside a shell frame. These
        # frames may retain WS_VISIBLE while DWM cloaks them between compositions.
        for cls in ("ApplicationFrameWindow", "Windows.UI.Core.CoreWindow"):
            hwnd = 0
            visited = set()
            while True:
                hwnd = win32gui.FindWindowEx(0, hwnd, cls, None)
                if not hwnd or hwnd in visited:
                    break
                visited.add(hwnd)
                try:
                    style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
                    if not style & win32con.WS_EX_TOPMOST or not win32gui.IsWindowVisible(hwnd):
                        continue
                    cloaked = wintypes.DWORD()
                    hr = ctypes.windll.dwmapi.DwmGetWindowAttribute(
                        wintypes.HWND(hwnd), 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
                    if hr == 0 and cloaked.value:
                        continue
                    if hwnd == self.shown:
                        return hwnd
                    frame = self.automation.ElementFromHandle(hwnd)
                    if frame and frame.FindFirst(4, self.condition):
                        self.shown = hwnd
                        return hwnd
                except (comtypes.COMError, pywintypes.error, ValueError):
                    # A presentation transition is not a safe time to claim digits.
                    return hwnd
        self.shown = 0
        return 0

