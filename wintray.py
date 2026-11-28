"""Windows notification area and sign-in launch for the desktop window."""

import ctypes as win
from ctypes import wintypes as wt
from hashlib import sha256
from pathlib import Path
from queue import Empty, SimpleQueue
import subprocess
import sys
import winreg


_user = win.WinDLL("user32", use_last_error=True)
_shell = win.WinDLL("shell32", use_last_error=True)
_kernel = win.WinDLL("kernel32", use_last_error=True)
_wndproc = win.WINFUNCTYPE(win.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
_run_key = r"Software\Microsoft\Windows\CurrentVersion\Run"
_tray_message = 0x8000 + 1


class _NotificationIcon(win.Structure):
    _fields_ = [
        ("size", wt.DWORD), ("window", wt.HWND), ("id", wt.UINT),
        ("flags", wt.UINT), ("message", wt.UINT), ("icon", wt.HICON),
        ("tip", wt.WCHAR * 128), ("state", wt.DWORD), ("state_mask", wt.DWORD),
        ("info", wt.WCHAR * 256), ("version", wt.UINT), ("title", wt.WCHAR * 64),
        ("info_flags", wt.DWORD), ("guid", win.c_byte * 16), ("balloon", wt.HICON),
    ]


class _WindowClass(win.Structure):
    _fields_ = [
        ("style", wt.UINT), ("proc", _wndproc), ("class_extra", win.c_int), ("window_extra", win.c_int),
        ("instance", wt.HINSTANCE), ("icon", wt.HICON), ("cursor", wt.HANDLE), ("background", wt.HBRUSH),
        ("menu", wt.LPCWSTR), ("name", wt.LPCWSTR),
    ]


_shell.Shell_NotifyIconW.argtypes = [wt.DWORD, win.POINTER(_NotificationIcon)]
_shell.Shell_NotifyIconW.restype = wt.BOOL
_user.RegisterClassW.argtypes = [win.POINTER(_WindowClass)]
_user.RegisterClassW.restype = wt.WORD
_user.UnregisterClassW.argtypes = [wt.LPCWSTR, wt.HINSTANCE]
_user.CreateWindowExW.argtypes = [
    wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, win.c_int, win.c_int, win.c_int, win.c_int,
    wt.HWND, wt.HMENU, wt.HINSTANCE, win.c_void_p,
]
_user.CreateWindowExW.restype = wt.HWND
_user.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
_user.DefWindowProcW.restype = win.c_ssize_t
_user.DestroyWindow.argtypes = [wt.HWND]
_user.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
_user.RegisterWindowMessageW.argtypes = [wt.LPCWSTR]
_user.RegisterWindowMessageW.restype = wt.UINT
_user.LoadIconW.argtypes = [wt.HINSTANCE, win.c_void_p]
_user.LoadIconW.restype = wt.HICON
_user.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT, win.c_int, win.c_int, wt.UINT]
_user.LoadImageW.restype = wt.HICON
_user.DestroyIcon.argtypes = [wt.HICON]
_user.SetForegroundWindow.argtypes = [wt.HWND]
_user.CreatePopupMenu.restype = wt.HMENU
_user.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, win.c_size_t, wt.LPCWSTR]
_user.TrackPopupMenu.argtypes = [wt.HMENU, wt.UINT, win.c_int, win.c_int, win.c_int, wt.HWND, win.c_void_p]
_user.TrackPopupMenu.restype = wt.UINT
_user.DestroyMenu.argtypes = [wt.HMENU]
_user.GetCursorPos.argtypes = [win.POINTER(wt.POINT)]
_kernel.CreateMutexW.argtypes = [win.c_void_p, wt.BOOL, wt.LPCWSTR]
_kernel.CreateMutexW.restype = wt.HANDLE
_kernel.CloseHandle.argtypes = [wt.HANDLE]
_kernel.GetModuleHandleW.argtypes = [wt.LPCWSTR]
_kernel.GetModuleHandleW.restype = wt.HMODULE


class DesktopInstance:
    def __init__(self, directory):
        identifier = sha256(str(directory).casefold().encode("utf-8")).hexdigest()[:16]
        name = f"Frelio.{identifier}"
        self.activate_message = _user.RegisterWindowMessageW(f"{name}.Activate")
        self.handle = _kernel.CreateMutexW(None, False, f"Local\\{name}")
        if not self.handle:
            raise win.WinError(win.get_last_error())
        self.exists = win.get_last_error() == 183  # ERROR_ALREADY_EXISTS

    def activate(self):
        _user.PostMessageW(0xFFFF, self.activate_message, 0, 0)  # HWND_BROADCAST

    def close(self):
        if self.handle:
            _kernel.CloseHandle(self.handle)
            self.handle = None


class TrayIcon:
    def __init__(self, show_window, exit_app, activation=0, *, icon_path):
        self.show_window = show_window
        self.exit_app = exit_app
        self.activation = activation
        self.visible = False
        self.actions = SimpleQueue()
        self.taskbar_created = _user.RegisterWindowMessageW("TaskbarCreated")
        self.callback = _wndproc(self._message)
        self.class_name = f"FrelioTray.{id(self)}"
        self.instance = _kernel.GetModuleHandleW(None)
        window_class = _WindowClass(proc=self.callback, instance=self.instance, name=self.class_name)
        if not _user.RegisterClassW(win.byref(window_class)):
            raise win.WinError(win.get_last_error())
        self.window = _user.CreateWindowExW(0, self.class_name, "", 0, 0, 0, 0, 0, None, None, self.instance, None)
        if not self.window:
            error = win.WinError(win.get_last_error())
            _user.UnregisterClassW(self.class_name, self.instance)
            raise error

        width = _user.GetSystemMetrics(49)  # SM_CXSMICON
        height = _user.GetSystemMetrics(50)  # SM_CYSMICON
        self.icon = _user.LoadImageW(None, str(icon_path), 1, width, height, 0x10)  # IMAGE_ICON, LR_LOADFROMFILE
        self.data = _NotificationIcon()
        self.data.size = win.sizeof(self.data)
        self.data.window = self.window
        self.data.id = 1
        self.data.flags = 0x01 | 0x02 | 0x04  # NIF_MESSAGE | NIF_ICON | NIF_TIP
        self.data.message = _tray_message
        self.data.icon = self.icon or _user.LoadIconW(None, 32512)  # IDI_APPLICATION
        self.data.tip = "Frelio"

    def _message(self, hwnd, message, wparam, lparam):
        if message == _tray_message:
            if lparam == 0x0202:  # WM_LBUTTONUP
                self.actions.put(self.show_window)
            elif lparam == 0x0205:  # WM_RBUTTONUP
                self.actions.put(self._context_menu)
            return 0
        if self.activation and message == self.activation:
            self.actions.put(self.show_window)
            return 0
        if self.taskbar_created and message == self.taskbar_created and self.visible:
            self.actions.put(self._restore_icon)
            return 0
        return _user.DefWindowProcW(hwnd, message, wparam, lparam)

    def dispatch(self):
        # Win32 callbacks never enter Tk while its native event loop owns the thread.
        while self.window:
            try:
                action = self.actions.get_nowait()
            except Empty:
                break
            action()

    def _restore_icon(self):
        if self.visible:
            self.visible = False
            self.add()

    def _context_menu(self):
        menu = _user.CreatePopupMenu()
        if not menu:
            return
        try:
            _user.AppendMenuW(menu, 0, 1, "打开 Frelio")
            _user.AppendMenuW(menu, 0, 2, "退出")
            cursor = wt.POINT()
            _user.GetCursorPos(win.byref(cursor))
            _user.SetForegroundWindow(self.window)
            action = _user.TrackPopupMenu(menu, 0x100 | 0x80 | 0x2, cursor.x, cursor.y, 0, self.window, None)
            _user.PostMessageW(self.window, 0, 0, 0)
        finally:
            _user.DestroyMenu(menu)
        if action == 1:
            self.show_window()
        elif action == 2:
            self.exit_app()

    def add(self):
        if not self.visible:
            self.visible = bool(_shell.Shell_NotifyIconW(0, win.byref(self.data)))
        return self.visible

    def remove(self):
        if self.visible:
            _shell.Shell_NotifyIconW(2, win.byref(self.data))
            self.visible = False

    def close(self):
        self.remove()
        if self.icon:
            _user.DestroyIcon(self.icon)
            self.icon = None
        if self.window:
            _user.DestroyWindow(self.window)
            self.window = None
            _user.UnregisterClassW(self.class_name, self.instance)


def _startup_command():
    executable = Path(sys.executable)
    if getattr(sys, "frozen", False):
        args = [str(executable)]
    else:
        windowed = executable.with_name("pythonw.exe")
        args = [str(windowed if windowed.is_file() else executable), str(Path(__file__).with_name("frelio.py").resolve())]
    return subprocess.list2cmdline([*args, "--tray"])


def starts_with_windows():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _run_key) as key:
            command, _ = winreg.QueryValueEx(key, "Frelio")
            return command == _startup_command()
    except FileNotFoundError:
        return False


def set_startup(enabled):
    if enabled:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _run_key, access=winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, "Frelio", 0, winreg.REG_SZ, _startup_command())
    elif starts_with_windows():
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _run_key, access=winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, "Frelio")
