"""Prepare the DirectShow filter and configure the workspace's PotPlayer copy."""

import ctypes as win
from ctypes import wintypes as wt
from importlib.util import find_spec
import os
from pathlib import Path
import re
from subprocess import list2cmdline
import sys
import winreg

from engine import DATA, ROOT, atomic_text


PLAYER_DIR = DATA / "potplayer" / "player"
PLAYER_EXE = PLAYER_DIR / "PotPlayerMini64.exe"
LIBAJI_DLL = DATA / "potplayer" / "frelio_libaji.dll"
FILTER = DATA / "potplayer" / "external-filter" / "frelio_vapoursynth_filter_64.ax"
BUNDLED_VSSCRIPT = ROOT / "runtime" / "vapoursynth" / "Lib" / "site-packages" / "vapoursynth" / "vsscript.dll"
FILTER_NAME = "Frelio VapourSynth Filter"
FILTER_CONFIG = FILTER.with_name("frelio_vapoursynth_filter.ini")
FILTER_SCRIPT = ROOT / "potplayer" / "frelio.vpy"
FILTER_CLSID = "{B5955464-4567-4A2D-855D-E2A439354DA0}"
LEGACY_FILTER_CLSID = "{3AB7506B-FC4A-4144-8EE3-A97FAB4F9CB3}"
VIDEO_TYPE = "{73646976-0000-0010-8000-00AA00389B71}"
VIDEO_SUBTYPES = ("NV12", "YV12", "I420", "IYUV", "P010", "P016", "P210", "P216", "YV24", "Y410", "Y416")


def _find_vsscript():
    if BUNDLED_VSSCRIPT.is_file():
        return BUNDLED_VSSCRIPT

    spec = find_spec("vapoursynth")
    if spec and spec.origin:
        installed = Path(spec.origin).with_name("vsscript.dll")
        if installed.is_file():
            return installed

    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            base = winreg.QueryValue(hive, rf"Software\Python\PythonCore\{version}\InstallPath")
        except FileNotFoundError:
            continue
        installed = Path(base) / "Lib" / "site-packages" / "vapoursynth" / "vsscript.dll"
        if installed.is_file():
            return installed
    raise FileNotFoundError(f"找不到内置或系统 Python {version} 对应的 VapourSynth 运行时")


def prepare_filter():
    if not all(path.is_file() for path in (FILTER, LIBAJI_DLL, FILTER_SCRIPT)):
        raise FileNotFoundError("缺少 Frelio 的外部滤镜、libaji 节点或处理脚本")
    vsscript = _find_vsscript()
    lines = FILTER_CONFIG.read_text(encoding="utf-8-sig").splitlines() if FILTER_CONFIG.is_file() else []
    options = [line for line in lines if not line.startswith(("ScriptFile=", "RemoteControl=", "VSScriptPath="))]
    options += [f"ScriptFile={FILTER_SCRIPT}", f"VSScriptPath={vsscript}", "RemoteControl=false"]
    atomic_text(FILTER_CONFIG, "\n".join(options) + "\n")


def change_system_filter_registration(owner, *, unregister=False):
    """Use the project's DirectShow filter to register or unregister its classes."""
    if unregister:
        if not FILTER.is_file():
            raise FileNotFoundError("缺少 Frelio 的外部滤镜")
    else:
        prepare_filter()
    shell = win.WinDLL("shell32", use_last_error=True)
    execute = shell.ShellExecuteW
    execute.argtypes = [wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, win.c_int]
    execute.restype = wt.HINSTANCE
    regsvr32 = Path(os.environ["SystemRoot"]) / "System32" / "regsvr32.exe"
    args = ["/u", str(FILTER)] if unregister else [str(FILTER)]
    result = execute(owner, "runas", str(regsvr32), list2cmdline(args), None, 1)
    if (result or 0) <= 32:
        error = win.get_last_error()
        if error == 1223:
            return False
        raise OSError(f"无法启动 Windows 滤镜注册工具（错误 {error or result}）")
    return True


def filter_status():
    """Inspect the system registration or Frelio's independent PotPlayer copy."""
    if not FILTER.is_file() or not LIBAJI_DLL.is_file():
        return False, "缺少外部滤镜或 libaji 节点"
    try:
        registered = winreg.QueryValue(winreg.HKEY_CLASSES_ROOT, rf"CLSID\{FILTER_CLSID}\InprocServer32")
    except OSError:
        registered = ""
    if registered and Path(registered) == FILTER and FILTER_CONFIG.is_file():
        return True, "Frelio 滤镜已在 Windows 注册"

    settings = PLAYER_DIR / "PotPlayerMini64.ini"
    if not PLAYER_EXE.is_file() or not settings.is_file():
        return False, "注册 Frelio 滤镜后，在 PotPlayer 中添加它"
    try:
        data = settings.read_bytes()
        text = data.decode("utf-16" if data.startswith(b"\xff\xfe") else "utf-8", errors="replace")
    except OSError:
        return False, "无法读取 PotPlayer 配置"
    ini_ok = False
    target_filter = str(FILTER).casefold()
    for match in re.finditer(r"(?ms)^\[Override\\(\d{4})\]\r?\n(.*?)(?=^\[|\Z)", text):
        block = match[2]
        if re.search(rf"(?im)^CLSID={re.escape(FILTER_CLSID)}\s*$", block):
            path_match = re.search(r"(?im)^Path=([^\r\n]*)", block)
            disabled = re.search(r"(?im)^Disabled=1\s*$", block)
            if path_match and path_match[1].strip().casefold() == target_filter and not disabled:
                ini_ok = True
            break
    if not ini_ok:
        return False, "尚未配置外部滤镜"
    loader = FILTER_CONFIG
    if not loader.is_file():
        return False, "缺少 VapourSynth 滤镜入口配置"
    try:
        lines = loader.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError:
        return False, "无法读取 VapourSynth 滤镜入口配置"
    script_ok = any(
        line.startswith("ScriptFile=") and line.split("=", 1)[1].strip().casefold() == str(FILTER_SCRIPT).casefold()
        for line in lines
    )
    if not script_ok:
        return False, "滤镜脚本路径需重新配置"
    return True, "外部滤镜已就绪"


def configure_filter():
    settings = PLAYER_DIR / "PotPlayerMini64.ini"
    if not PLAYER_EXE.is_file() or not settings.is_file():
        raise FileNotFoundError("缺少 Frelio 的独立 PotPlayer 副本")
    prepare_filter()
    data = settings.read_bytes()
    encoding = "utf-16" if data.startswith(b"\xff\xfe") else "utf-8"
    text = data.decode(encoding)
    sections = list(re.finditer(r"(?ms)^\[Override\\(\d{4})\]\r?\n(.*?)(?=^\[|\Z)", text))
    for match in sections:
        block = match[2]
        clsid = re.search(r"(?im)^CLSID=([^\r\n]*)", block)
        path = re.search(r"(?im)^Path=([^\r\n]*)", block)
        owns_legacy = (clsid and clsid[1].upper() == LEGACY_FILTER_CLSID and path
                       and Path(path[1]) == FILTER.with_name("vapoursynth_filter_64.ax"))
        if clsid and (clsid[1].upper() == FILTER_CLSID or owns_legacy):
            block = re.sub(r"(?im)^CLSID=[^\r\n]*", f"CLSID={FILTER_CLSID}", block)
            block = re.sub(r"(?im)^Name=[^\r\n]*", f"Name={FILTER_NAME}", block)
            block, count = re.subn(r"(?m)^Path=[^\r\n]*", lambda _: f"Path={FILTER}", block)
            if not count:
                block = block.rstrip() + f"\r\nPath={FILTER}\r\n\r\n"
            block = re.sub(r"(?m)^Disabled=1", "Disabled=0", block)
            configured = text[:match.start(2)] + block + text[match.end(2):]
            break
    else:
        subtypes = [
            f"{{{int.from_bytes(value.encode('ascii'), 'little'):08X}-0000-0010-8000-00AA00389B71}}"
            for value in VIDEO_SUBTYPES
        ]
        subtypes.append("{E436EB7E-524F-11CE-9F53-0020AF0BA770}")  # RGB32
        formats = "".join(f"mod{index * 2:04}={VIDEO_TYPE}\r\nmod{index * 2 + 1:04}={subtype}\r\n"
                          for index, subtype in enumerate(subtypes))
        block = (
            f"CLSID={FILTER_CLSID}\r\nDisabled=0\r\nFilterType=0\r\nMerit=2097153\r\nMeritHi=0\r\n"
            f"{formats}"
            f"Name={FILTER_NAME}\r\nPath={FILTER}\r\nType=1\r\n\r\n"
        )
        number = 0
        for section in sections:
            if int(section[1]) != number or re.search(r"(?m)^Type=-2\s*$", section[2]):
                position = section.start()
                entry = f"[Override\\{number:04}]\r\n{block}"
                if int(section[1]) == number:
                    sentinel = text[position:section.end()].replace(section[1], f"{number + 1:04}", 1)
                    configured = text[:position] + entry + sentinel + text[section.end():]
                else:
                    configured = text[:position] + entry + text[position:]
                break
            number += 1
        else:
            configured = text.rstrip() + f"\r\n\r\n[Override\\{number:04}]\r\n" + block
    if configured != text:
        settings.write_bytes(configured.encode(encoding))


def is_potplayer_alive(pid):
    """Verify that a process reporting Frelio filter telemetry is PotPlayer."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    kernel = win.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    kernel.OpenProcess.restype = wt.HANDLE
    kernel.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    kernel.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, win.POINTER(wt.DWORD)]
    kernel.QueryFullProcessImageNameW.restype = wt.BOOL
    kernel.CloseHandle.argtypes = [wt.HANDLE]
    # SYNCHRONIZE (0x00100000) | PROCESS_QUERY_LIMITED_INFORMATION (0x1000)
    handle = kernel.OpenProcess(0x00101000, False, pid)
    if not handle:
        return False
    try:
        if kernel.WaitForSingleObject(handle, 0) != 258:  # WAIT_TIMEOUT
            return False
        size = wt.DWORD(512)
        buf = win.create_unicode_buffer(size.value)
        if kernel.QueryFullProcessImageNameW(handle, 0, buf, win.byref(size)):
            return Path(buf.value).name.casefold() in {"potplayermini64.exe", "potplayer64.exe"}
        return False
    finally:
        kernel.CloseHandle(handle)
