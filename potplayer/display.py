"""Read the refresh rate when PotPlayer builds its DirectShow graph."""

import ctypes as win
from ctypes import wintypes as wt
import os


class MonitorInfo(win.Structure):
    _fields_ = [
        ("size", wt.DWORD), ("monitor", wt.RECT), ("work", wt.RECT),
        ("flags", wt.DWORD), ("device", wt.WCHAR * 32),
    ]


class DisplayMode(win.Structure):
    # DEVMODEW with the display union represented by its 16-byte storage.
    _fields_ = [
        ("device", wt.WCHAR * 32), ("versions", wt.WORD * 2), ("size", wt.WORD),
        ("driver_extra", wt.WORD), ("fields", wt.DWORD), ("display_union", wt.DWORD * 4),
        ("print_fields", wt.SHORT * 5), ("form", wt.WCHAR * 32), ("log_pixels", wt.WORD),
        ("dimensions", wt.DWORD * 4), ("frequency", wt.DWORD), ("remaining", wt.DWORD * 8),
    ]


def current_display():
    user = win.WinDLL("user32")
    callback = win.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    user.EnumWindows.argtypes = [callback, wt.LPARAM]
    user.GetWindowThreadProcessId.argtypes = [wt.HWND, win.POINTER(wt.DWORD)]
    user.IsWindowVisible.argtypes = [wt.HWND]
    user.GetWindow.argtypes = [wt.HWND, wt.UINT]
    user.GetWindow.restype = wt.HWND
    user.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
    user.MonitorFromWindow.restype = wt.HMONITOR
    user.GetMonitorInfoW.argtypes = [wt.HMONITOR, win.POINTER(MonitorInfo)]
    user.EnumDisplaySettingsW.argtypes = [wt.LPCWSTR, wt.DWORD, win.POINTER(DisplayMode)]
    current_pid = os.getpid()
    window = None

    @callback
    def find(handle, _):
        nonlocal window
        pid = wt.DWORD()
        user.GetWindowThreadProcessId(handle, win.byref(pid))
        if pid.value == current_pid and user.IsWindowVisible(handle) and not user.GetWindow(handle, 4):
            window = handle
            return False
        return True

    user.EnumWindows(find, 0)
    if window:
        output = user.MonitorFromWindow(window, 2)
        info = MonitorInfo(size=win.sizeof(MonitorInfo))
        mode = DisplayMode(size=win.sizeof(DisplayMode))
        if output and user.GetMonitorInfoW(output, win.byref(info)) and user.EnumDisplaySettingsW(
            info.device, 0xFFFFFFFF, win.byref(mode)
        ) and mode.frequency > 1:
            return float(mode.frequency), info.device
    return 60.0, ""
