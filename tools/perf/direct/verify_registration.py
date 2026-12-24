"""Test a locally built Frelio AX or renderer in an isolated process and app hive.

Registry redirection is not an executable sandbox. Use only a trusted local build.
No regsvr32, elevation, player or GPU device is needed.
"""
import ctypes as c
from ctypes import wintypes as w
from contextlib import ExitStack
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import uuid
import winreg as reg


RENDERER = (
    "{719B1B65-4E5C-4D9A-9436-36D172590B2B}",
    "{701EF6A6-7ACE-4820-820C-7E553EBB1DFE}",
    "{56837BB8-7DAA-4B24-BEE1-5487A7C744A3}",
)
MPCVR = (
    "{71F080AA-8661-4093-B15E-4F6903E77D0A}",
    "{DA46D181-07D6-441D-B314-019AEB10148A}",
    "{D697132B-FCA4-4401-8869-D3B39D0750DB}",
)
FILTER = (
    "{B5955464-4567-4A2D-855D-E2A439354DA0}",
    "{FC2083E8-EAF1-4B5B-B75A-4606F2AB9812}",
    "{9ED248AF-662E-4ED2-A478-12444D239098}",
)
VAPOURSYNTH = (
    "{3AB7506B-FC4A-4144-8EE3-A97FAB4F9CB3}",
    "{22366882-6669-4403-A5D7-BFEB53EA88E5}",
    "{4661947B-F51B-4B22-A023-482426611B1D}",
)
BUILDS = {
    "FrelioVideoRenderer64.ax": (RENDERER, MPCVR, "Frelio Video Renderer", (2, 0x200000, 1)),
    "frelio_vapoursynth_filter_64.ax": (FILTER, VAPOURSYNTH, "Frelio VapourSynth Filter", (2, 0x200001, 2)),
}
INSTANCE = r"CLSID\{083863F1-70DE-11d0-BD40-00A0C911CE86}\Instance" + "\\"
NOT_OWNER = 0x80070120


def check(error):
    if error:
        raise OSError(error, c.FormatError(error))


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def bind(lib, name, *args):
    fn = getattr(lib, name)
    fn.argtypes = args
    fn.restype = w.LONG
    return fn


def create_hive(path, handles):
    # Save a new empty file, writable only by this user, then open it as an app hive.
    adv = c.WinDLL("advapi32", use_last_error=True)
    off = c.WinDLL("offreg", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
    kernel = c.WinDLL("kernel32")
    h = w.HANDLE()
    hp = c.POINTER(w.HANDLE)
    with ExitStack() as close:
        check(bind(off, "ORCreateHive", hp)(c.byref(h)))
        close.callback(bind(off, "ORCloseHive", w.HANDLE), h)
        token = w.HANDLE()
        if not bind(adv, "OpenProcessToken", w.HANDLE, w.DWORD, hp)(-1, 8, c.byref(token)):
            raise c.WinError(c.get_last_error())
        close.callback(kernel.CloseHandle, token)
        user = c.create_string_buffer(512)
        needed = w.DWORD()
        if not bind(adv, "GetTokenInformation", w.HANDLE, c.c_int, c.c_void_p, w.DWORD,
                    c.POINTER(w.DWORD))(token, 1, user, len(user), c.byref(needed)):
            raise c.WinError(c.get_last_error())
        sid = w.LPWSTR()
        if not bind(adv, "ConvertSidToStringSidW", w.HANDLE, c.POINTER(w.LPWSTR))(
                w.HANDLE.from_buffer(user), c.byref(sid)):
            raise c.WinError(c.get_last_error())
        close.callback(kernel.LocalFree, sid)
        descriptor = w.HANDLE()
        convert = bind(adv, "ConvertStringSecurityDescriptorToSecurityDescriptorW",
                       w.LPCWSTR, w.DWORD, hp, c.c_void_p)
        if not convert(f"D:P(A;;KA;;;{sid.value})", 1, c.byref(descriptor), None):
            raise c.WinError(c.get_last_error())
        close.callback(kernel.LocalFree, descriptor)
        check(bind(off, "ORSetKeySecurity", w.HANDLE, w.DWORD, w.HANDLE)(h, 4, descriptor))
        check(bind(off, "ORSaveHive", w.HANDLE, w.LPCWSTR, w.DWORD, w.DWORD)(h, str(path), 6, 1))
    # REG_PROCESS_APPKEY prevents another process from opening our private hive.
    check(bind(adv, "RegLoadAppKeyW", w.LPCWSTR, hp, w.DWORD, w.DWORD, w.DWORD)(
        str(path), c.byref(h), reg.KEY_READ | reg.KEY_WRITE, 1, 0))
    handles.callback(reg.CloseKey, h.value)
    machine = handles.enter_context(reg.CreateKey(h.value, "Machine"))
    classes = handles.enter_context(reg.CreateKey(machine, r"Software\Classes"))
    user = handles.enter_context(reg.CreateKey(h.value, "User"))
    users = handles.enter_context(reg.CreateKey(h.value, "Users"))
    domains = ((reg.HKEY_CLASSES_ROOT, classes), (reg.HKEY_LOCAL_MACHINE, machine),
               (reg.HKEY_CURRENT_USER, user), (reg.HKEY_USERS, users))
    override = bind(adv, "RegOverridePredefKey", w.HKEY, w.HKEY)

    # All writes before redirection already use the private hive handle.
    for key, target in domains:
        reg.SetValue(target, "FrelioSandboxProof", reg.REG_SZ, str(path))
        predefined = c.c_void_p(c.c_int32(int(key)).value)
        check(override(predefined, int(target)))
        handles.callback(override, predefined, None)
    for key, _ in domains:
        require(reg.QueryValue(key, "FrelioSandboxProof") == str(path), "Registry redirection failed")
    return classes


def server(guid):
    return "CLSID\\" + guid + "\\InprocServer32"


def read_value(key, subkey):
    try:
        return reg.QueryValue(key, subkey)
    except FileNotFoundError:
        return None


def verify(key, path, file=None):
    ids, original, friendly, metadata = BUILDS[file or AX_NAME]
    require(all(read_value(key, server(g)) == "original" for g in original), "Original COM key changed")
    require(read_value(key, INSTANCE + original[0]) == "original", "Original category key changed")
    for guid in ids:
        require(read_value(key, server(guid)) == path, f"Wrong server path for {guid}")
    if path is None:
        try:
            with reg.OpenKey(key, INSTANCE + ids[0]):
                raise RuntimeError("The DirectShow entry was not removed")
        except FileNotFoundError:
            return
    with reg.OpenKey(key, INSTANCE + ids[0]) as entry:
        name = reg.QueryValueEx(entry, "FriendlyName")[0]
        require(name == friendly, f"Unexpected name {name}")
        require(reg.QueryValueEx(entry, "CLSID")[0].upper() == ids[0], "Unexpected filter ID")
        ver, merit, pins = struct.unpack_from("<III", reg.QueryValueEx(entry, "FilterData")[0])
        require((ver, merit, pins) == metadata, f"Unexpected DirectShow metadata {(ver, merit, pins)}")


def class_factories(ax):
    # Query factories without creating a renderer or touching a GPU.
    get = bind(ax, "DllGetClassObject", c.c_void_p, c.c_void_p, c.POINTER(w.HANDLE))
    iid = uuid.UUID("00000001-0000-0000-C000-000000000046").bytes_le
    for guid in CLASSES + ORIGINAL:
        obj = w.HANDLE()
        hr = get(uuid.UUID(guid).bytes_le, iid, c.byref(obj))
        require((hr == 0) == bool(obj) == (guid in CLASSES), f"Wrong class factory for {guid}")
        if obj:
            table = c.cast(obj, c.POINTER(c.POINTER(c.c_void_p))).contents
            c.WINFUNCTYPE(c.c_ulong, w.HANDLE)(table[2])(obj)


def registration(ax, install, expected=0):
    name = "DllRegisterServer" if install else "DllUnregisterServer"
    hr = bind(ax, name)() & 0xffffffff
    require(hr == expected, f"{name} returned {hr:#x}, expected {expected:#x}")


def replace_during_uninstall(old, new):
    # Hold the same lock as the installers. This thread can register a new
    # location recursively while an obsolete uninstaller blocks on the lock.
    prefix = "FrelioVideoRenderer" if CLASSES == RENDERER else "FrelioVapourSynthFilter"
    name = f"Global\\{prefix}.{CLASSES[0][1:9]}.Registration"
    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = (w.LPVOID, w.BOOL, w.LPCWSTR)
    kernel.CreateMutexW.restype = w.HANDLE
    mutex = kernel.CreateMutexW(None, False, name)
    if not mutex:
        raise c.WinError(c.get_last_error())
    started, finished = threading.Event(), threading.Event()
    result = []

    def remove_old():
        uninstall = bind(old, "DllUnregisterServer")
        started.set()
        result.append(uninstall() & 0xffffffff)
        finished.set()

    worker = threading.Thread(target=remove_old)
    try:
        wait = bind(kernel, "WaitForSingleObject", w.HANDLE, w.DWORD)
        require(wait(mutex, 1000) in (0, 128), "Could not acquire the registration lock")
        try:
            worker.start()
            require(started.wait(2) and not finished.wait(0.1), "Uninstall bypassed the registration lock")
            registration(new, True)
        finally:
            bind(kernel, "ReleaseMutex", w.HANDLE)(mutex)
    finally:
        if worker.ident is not None:
            worker.join()
        bind(kernel, "CloseHandle", w.HANDLE)(mutex)
    require(result == [NOT_OWNER], f"Stale uninstall returned {result}")


def paired(ax, install, expected=0, token="FrelioPair"):
    hr = bind(ax, "DllInstall", w.BOOL, w.LPCWSTR)(install, token) & 0xffffffff
    if expected is None:
        require(hr & 0x80000000, f"Unexpected success for {token}")
    else:
        require(hr == expected, f"DllInstall returned {hr:#x}, expected {expected:#x}")


def exercise_pair(classes, path, renderer, folder):
    def copy_to(name, companion):
        base = folder / name
        ax_path = base / "external-filter" / path.name
        vr_path = base / "renderer" / renderer.name
        ax_path.parent.mkdir(parents=True)
        vr_path.parent.mkdir()
        shutil.copyfile(path, ax_path)
        if companion:
            shutil.copyfile(companion, vr_path)
        return c.WinDLL(str(ax_path)), ax_path, vr_path

    def check_pair(ax_path=None, vr_path=None):
        verify(classes, str(ax_path) if ax_path else None, path.name)
        verify(classes, str(vr_path) if vr_path else None, renderer.name)

    old, prev_ax, prev_vr = copy_to("old package", renderer)
    new, next_ax, next_vr = copy_to("新目录", renderer)
    missing, _, _ = copy_to("incomplete", None)
    wrong, _, _ = copy_to("mismatched", path)
    paired(old, True, 0x80070057, token=None)
    paired(old, True, 0x80070057, token=str(next_vr))
    paired(old, True, 0x80070057, token="FrelioPair other")
    paired(missing, True, None)
    paired(wrong, True, 0x80040111)
    check_pair()

    registration(old, True)
    check_pair(prev_ax, None)
    for _ in range(2):
        paired(old, True)
        check_pair(prev_ax, prev_vr)
    paired(missing, True, None)
    check_pair(prev_ax, prev_vr)
    registration(c.WinDLL(str(next_vr)), True)
    paired(old, False, NOT_OWNER)
    paired(new, False, NOT_OWNER)
    check_pair(prev_ax, next_vr)
    paired(new, True)
    paired(old, False, NOT_OWNER)
    check_pair(next_ax, next_vr)
    for guid in (FILTER[2], RENDERER[1]):
        reg.SetValue(classes, server(guid), reg.REG_SZ, "different")
        paired(new, False, NOT_OWNER)
        for main, expected in ((FILTER[0], next_ax), (RENDERER[0], next_vr)):
            require(read_value(classes, server(main)) == str(expected), "Partial pair removal")
        paired(new, True)
        check_pair(next_ax, next_vr)

    # Lost category records, damaged paths and half-uninstalled copies can be repaired.
    reg.DeleteKey(classes, INSTANCE + FILTER[0])
    reg.DeleteKey(classes, INSTANCE + RENDERER[0])
    for guid in FILTER + RENDERER:
        reg.SetValue(classes, server(guid), reg.REG_SZ, str(folder / "stale" / "missing.ax"))
    paired(new, True)
    check_pair(next_ax, next_vr)
    registration(new, False)
    check_pair(None, next_vr)
    for _ in range(2):
        paired(new, False)
        check_pair()
    print("Paired registration, repair, ownership checks and removal passed.")


def exercise(path, folder):
    second = folder / "second" / path.name
    second.parent.mkdir()
    shutil.copyfile(path, second)
    related = FILTER + RENDERER + VAPOURSYNTH + MPCVR
    before = [read_value(reg.HKEY_CLASSES_ROOT, server(g)) for g in related]
    with ExitStack() as handles:
        classes = create_hive(folder / "offline.dat", handles)
        ole = c.OleDLL("ole32")
        ole.CoInitialize(None)
        handles.callback(ole.CoUninitialize)
        for g in VAPOURSYNTH + MPCVR:
            reg.SetValue(classes, server(g), reg.REG_SZ, "original")
        for g in (VAPOURSYNTH[0], MPCVR[0]):
            reg.SetValue(classes, INSTANCE + g, reg.REG_SZ, "original")
        for guid, dll in (("{CDA42200-BD88-11D0-BD4E-00A0C911CE86}", "quartz.dll"),
                          ("{E436EBB2-524F-11CE-9F53-0020AF0BA770}", "quartz.dll"),
                          ("{62BE5D10-60EB-11D0-BD3B-00A0C911CE86}", "devenum.dll")):
            with reg.CreateKey(classes, server(guid)) as subkey:
                location = Path(os.environ["SystemRoot"]) / "System32" / dll
                reg.SetValueEx(subkey, None, 0, reg.REG_SZ, str(location))
                reg.SetValueEx(subkey, "ThreadingModel", 0, reg.REG_SZ, "Both")
        old, new = c.WinDLL(str(path)), c.WinDLL(str(second))
        require(old._handle != new._handle, "Expected two independent DLLs")
        class_factories(old)
        for _ in range(2):
            registration(old, True)
            verify(classes, str(path))
        replace_during_uninstall(old, new)
        verify(classes, str(second))
        registration(old, False, NOT_OWNER)
        verify(classes, str(second))
        reg.SetValue(classes, server(CLASSES[2]), reg.REG_SZ, str(path))
        registration(new, False, NOT_OWNER)
        require(read_value(classes, server(CLASSES[0])) == str(second), "Partial removal")
        registration(new, True)
        verify(classes, str(second))
        for guid in CLASSES:
            reg.SetValue(classes, server(guid), reg.REG_SZ, str(folder / "missing" / path.name))
        registration(new, False, NOT_OWNER)
        registration(new, True)
        verify(classes, str(second))
        for _ in range(2):
            registration(new, False)
            verify(classes, None)
        if CLASSES == FILTER:
            renderer = path.with_name("FrelioVideoRenderer64.ax")
            if path.parent.name == "external-filter":
                renderer = path.parent.parent / "renderer" / renderer.name
            require(renderer.is_file(), f"Missing companion {renderer}")
            exercise_pair(classes, path, renderer, folder)
    after = [read_value(reg.HKEY_CLASSES_ROOT, server(g)) for g in related]
    require(before == after, "System class registration changed during the test")
    print(f"{FRIENDLY_NAME} passed isolated registration, replacement, stale uninstall and coexistence checks.")


if __name__ == "__main__":
    path = Path(sys.argv[1]).resolve(strict=True)
    require(path.name in BUILDS and c.sizeof(c.c_void_p) == 8,
            "Use 64-bit Python with the private filter or renderer build")
    AX_NAME = path.name
    CLASSES, ORIGINAL, FRIENDLY_NAME, METADATA = BUILDS[AX_NAME]
    if len(sys.argv) == 2:
        # Let the child exit and release DLLs and hive handles before cleanup.
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([sys.executable, "-I", __file__, str(path), tmp], check=True)
    else:
        exercise(path, Path(sys.argv[2]))
