"""Invalidate Chromium candidates on keyboard activity hidden by its UIA provider."""
import ctypes as C
from ctypes import wintypes as W

_user32 = C.WinDLL("user32", use_last_error=True)


class Device(C.Structure):
    _fields_ = [("page", W.USHORT), ("usage", W.USHORT), ("flags", W.DWORD), ("target", W.HWND)]


class Header(C.Structure):
    _fields_ = [("kind", W.DWORD), ("size", W.DWORD), ("device", W.HANDLE), ("param", W.WPARAM)]


class KeyboardPacket(C.Structure):
    _fields_ = [("header", Header), ("scan", W.USHORT), ("flags", W.USHORT),
                ("reserved", W.USHORT), ("virtual_key", W.USHORT),
                ("message", W.UINT), ("extra", W.ULONG)]


def register(window):
    # Notifications, with no suppression of the application's actual input.
    device = Device(1, 6, 0x100, window)
    return bool(_user32.RegisterRawInputDevices(C.byref(device), 1, C.sizeof(device)))


def invalidates(handle, bindings, on_enter=None, on_key=None):
    # Discard the packet immediately. The learning gate retains only the
    # control, a short expiry, a count and a paste flag, never the keys.
    packet = KeyboardPacket()
    size = W.UINT(C.sizeof(packet))
    copied = _user32.GetRawInputData(W.HANDLE(handle), 0x10000003, C.byref(packet),
                                    C.byref(size), C.sizeof(Header))
    if copied != C.sizeof(packet):
        return True
    if packet.header.kind != 1:
        return False
    key = packet.virtual_key
    if on_key:
        on_key(key, bool(packet.flags & 1))
    if packet.flags & 1:
        return False
    modifier = {0x11:2, 0x12:1, 0x10:4, 0x5B:8, 0x5C:8}.get(key)
    if modifier and any(mods & modifier for mods, _ in bindings):
        return False
    active = 0
    for bit, vks in ((1,(0x12,)), (2,(0x11,)), (4,(0x10,)), (8,(0x5B,0x5C))):
        if any(_user32.GetAsyncKeyState(vk) & 0x8000 for vk in vks):
            active |= bit
    if on_enter and key==0x0D and active in (0,2) and (active,key) not in bindings:
        on_enter()
    return (active, key) not in bindings
