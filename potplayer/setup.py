"""Prepare the DirectShow filter and configure the workspace's PotPlayer copy."""

import ctypes as win
from ctypes import wintypes as wt
import os
from pathlib import Path
import re
from subprocess import list2cmdline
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
VIDEO_TYPE = "{73646976-0000-0010-8000-00AA00389B71}"
VIDEO_SUBTYPES = ("NV12", "YV12", "I420", "IYUV", "P010", "P016", "P210", "P216", "YV24", "Y410", "Y416")


def prepare_filter():
    if not all(path.is_file() for path in (FILTER, LIBAJI_DLL, FILTER_SCRIPT)):
        raise FileNotFoundError("缺少 Frelio 的外部滤镜、libaji 节点或处理脚本")
    if not BUNDLED_VSSCRIPT.is_file():
        raise FileNotFoundError("缺少随包的 VapourSynth 运行时，请重新解压完整发行包")
    try:
        lines = FILTER_CONFIG.read_text(encoding="utf-8-sig").splitlines()
    except (FileNotFoundError, UnicodeError):
        lines = []
    section = next((i for i, line in enumerate(lines) if line.lstrip().startswith("[")), len(lines))
    options = [f"ScriptFile={FILTER_SCRIPT}", f"VSScriptPath={BUNDLED_VSSCRIPT}", "RemoteControl=false"]
    options.extend(line for line in lines[:section]
                   if line.partition("=")[0].strip().casefold() not in {"scriptfile", "remotecontrol", "vsscriptpath"})
    options.extend(lines[section:])
    atomic_text(FILTER_CONFIG, "\n".join(options) + "\n")


def change_system_filter_registration(owner, *, unregister=False):
    """Use the project's DirectShow filter to register or unregister its classes."""
    if unregister:
        registered = _registered_filter()
        if registered is None:
            raise OSError("Windows 中没有已注册的 Frelio 滤镜")
        if registered != FILTER and registered.is_file():
            raise OSError(f"当前注册的滤镜位于 {registered}，请在对应的 Frelio 目录中注销")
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


def _registered_filter():
    try:
        return Path(winreg.QueryValue(winreg.HKEY_CLASSES_ROOT, rf"CLSID\{FILTER_CLSID}\InprocServer32"))
    except FileNotFoundError:
        return None


def filter_status():
    """Check that Windows points to this installation of the Frelio filter."""
    if not FILTER.is_file() or not LIBAJI_DLL.is_file():
        return False, "缺少外部滤镜或 libaji 节点"
    try:
        registered = _registered_filter()
    except OSError as error:
        return False, f"无法读取 Windows 滤镜注册信息：{error}"
    if registered == FILTER and FILTER_CONFIG.is_file():
        if not BUNDLED_VSSCRIPT.is_file() or not FILTER_SCRIPT.is_file():
            return False, "缺少处理脚本或 VapourSynth 运行时，请重新解压完整发行包"
        try:
            options = {}
            for line in FILTER_CONFIG.read_text(encoding="utf-8-sig").splitlines():
                if line.lstrip().startswith("["):
                    break
                key, sep, value = line.partition("=")
                if sep:
                    options.setdefault(key.strip().casefold(), value.strip())
        except (OSError, UnicodeError):
            return False, "无法读取滤镜配置，请重新注册"
        if (Path(options.get("scriptfile", "")) != FILTER_SCRIPT
                or Path(options.get("vsscriptpath", "")) != BUNDLED_VSSCRIPT):
            return False, "滤镜配置指向的脚本或运行时有误，请重新注册"
        return True, "Frelio 滤镜已在 Windows 注册"

    if registered == FILTER:
        return False, "缺少滤镜配置，点击「注册」即可修复"
    if registered:
        if registered.is_file():
            return False, "滤镜已注册到另一份 Frelio，点击「注册」即可切换到本目录"
        return False, "原滤镜文件已移除，点击「注册」即可修复"
    return False, "注册 Frelio 滤镜后，在 PotPlayer 中添加它"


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
        if clsid and clsid[1].upper() == FILTER_CLSID:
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
