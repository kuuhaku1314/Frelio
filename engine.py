"""The AnimeJaNai process and its Windows JSON IPC connection."""

import ctypes as win
from ctypes import wintypes as wt
import json
import msvcrt
import os
from pathlib import Path
from queue import Empty, Queue
import shutil
import subprocess
import sys
import threading
import time
import uuid


ROOT = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
ASSETS = Path(getattr(sys, "_MEIPASS", ROOT))
RUNTIME = ROOT / "runtime"
DATA = ROOT / "data"
INFERENCE = RUNTIME / "animejanai" / "inference"
MODELS = RUNTIME / "animejanai" / "onnx"
RIFE = RUNTIME / "animejanai" / "rife"


def atomic_text(path, content):
    temp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.new")
    try:
        temp.write_text(content, encoding="utf-8")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def filter_option(config, stats, slot=0, *, models=MODELS, rife=RIFE):
    options = {
        "lib": INFERENCE / "aji.dll", "conf": config, "stats": stats,
        "model-dir": models, "rife-model-dir": rife, "stream-mode": "required", "slot": slot,
    }
    # mpv's length-quoted syntax preserves the colon in absolute drive paths.
    filter_string = "@aji:animejanai"
    for key, value in options.items():
        value = str(value)
        filter_string += f":{key}=%{len(value.encode('utf-8'))}%{value}"
    return filter_string


def native_model_dirs(session, stages=()):
    # stream-mode=required prohibits builds but can still load cached engines.
    # The per-session directories expose ONNX inputs only.
    models, rife = session / "onnx", session / "rife"
    for directory in (models, rife):
        directory.mkdir(exist_ok=True)
    for stage in stages:
        source, target = (RIFE, rife) if stage.kind == "rife" else (MODELS, models)
        dest = target / stage.model
        if not dest.exists():
            try:
                os.link(source / stage.model, dest)
            except OSError:
                temp = dest.with_suffix(".tmp")
                try:
                    shutil.copyfile(source / stage.model, temp)
                    temp.replace(dest)
                finally:
                    temp.unlink(missing_ok=True)
    return models, rife


def native_args(screen=None, fullscreen=False, sync="audio"):
    args = [
        str(RUNTIME / "mpv.exe"), "--no-config", "--load-scripts=no", "--no-terminal",
        "--vo=gpu-next", "--gpu-api=vulkan", "--profile=high-quality",
        "--vulkan-queue-count=3", "--hwdec=nvdec", f"--video-sync={sync}",
        "--audio-buffer=0.6", "--hr-seek=yes", "--autofit=75%x75%",
        "--input-builtin-bindings=yes", "--save-position-on-quit=no",
        f"--gpu-shader-cache-dir={DATA / 'shader-cache'}", f"--icc-cache-dir={DATA / 'icc-cache'}",
    ]
    if screen is not None:
        args += [f"--screen={screen}", f"--fs-screen={screen}"]
    if fullscreen:
        args.append("--fullscreen=yes")
    return args


class IpcError(RuntimeError):
    pass


class MpvPipe:
    def __init__(self, name, process=None, timeout=8):
        deadline = time.monotonic() + timeout
        while True:
            try:
                self.stream = open(name, "r+b", buffering=0)
                break
            except OSError as error:
                if process is not None and process.poll() is not None:
                    raise IpcError(f"mpv 已退出（{process.returncode}）") from error
                if time.monotonic() >= deadline:
                    raise IpcError("无法连接 mpv 的 IPC 管道") from error
                time.sleep(0.04)
        self.events = Queue()
        self.pending = {}
        self.lock = threading.Lock()
        self.sequence = 0
        self.closed = False
        self.wake = threading.Event()
        self.kernel = win.WinDLL("kernel32", use_last_error=True)
        self.kernel.PeekNamedPipe.argtypes = [
            wt.HANDLE, win.c_void_p, wt.DWORD, win.c_void_p,
            win.POINTER(wt.DWORD), win.c_void_p,
        ]
        self.handle = msvcrt.get_osfhandle(self.stream.fileno())
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        buffer = b""
        try:
            while not self.closed:
                available = wt.DWORD()
                if not self.kernel.PeekNamedPipe(self.handle, None, 0, None, win.byref(available), None):
                    break
                if not available.value:
                    self.wake.wait(0.004 if self.pending else 0.04)
                    self.wake.clear()
                    continue
                chunk = self.stream.read(min(available.value, 65536))
                if not chunk:
                    break
                lines = (buffer + chunk).split(b"\n")
                buffer = lines.pop()
                for line in lines:
                    message = json.loads(line)
                    if "request_id" not in message:
                        self.events.put(message)
                        continue
                    with self.lock:
                        response = self.pending.pop(message["request_id"], None)
                    if response is not None:
                        response.put(message)
        except (OSError, ValueError):
            pass
        finally:
            with self.lock:
                self.closed = True
                for response in self.pending.values():
                    response.put({"error": "mpv disconnected"})
                self.pending.clear()
            self.events.put({"event": "disconnected"})

    def _request(self, commands, timeout):
        requests, responses = [], {}
        with self.lock:
            if self.closed:
                raise IpcError("mpv 已断开")
            for args in commands:
                self.sequence += 1
                sequence = self.sequence
                response = Queue(maxsize=1)
                self.pending[sequence] = responses[sequence] = response
                requests.append(json.dumps({"command": args, "request_id": sequence}, ensure_ascii=False))
            try:
                self.stream.write(("\n".join(requests) + "\n").encode("utf-8"))
                self.wake.set()
            except OSError as error:
                for sequence in responses:
                    self.pending.pop(sequence, None)
                raise IpcError(f"mpv 写入失败（{commands[0][0]}）") from error
        deadline = time.monotonic() + timeout
        try:
            return [response.get(timeout=max(0, deadline - time.monotonic())) for response in responses.values()]
        except Empty as error:
            with self.lock:
                for sequence in responses:
                    self.pending.pop(sequence, None)
            raise IpcError(f"mpv 响应超时（{commands[0][0]}）") from error

    def command(self, *args, timeout=4, optional=False):
        result, = self._request([args], timeout)
        if result.get("error") == "success":
            return result.get("data")
        if optional and result.get("error") in {"property unavailable", "property not found"}:
            return None
        raise IpcError(f"{args[0]} · {result.get('error', 'unknown error')}")

    def get(self, name):
        return self.command("get_property", name, optional=True)

    def snapshot(self, names):
        replies = self._request([("get_property", name) for name in names], 4)
        return {name: reply.get("data") for name, reply in zip(names, replies)}

    def close(self):
        self.closed = True
        self.wake.set()
        self.reader.join(timeout=0.5)
        self.stream.close()


class _BasicLimits(win.Structure):
    _fields_ = [
        ("process_time", win.c_int64), ("job_time", win.c_int64), ("flags", wt.DWORD),
        ("min_working_set", win.c_size_t), ("max_working_set", win.c_size_t),
        ("active_processes", wt.DWORD), ("affinity", win.c_size_t),
        ("priority", wt.DWORD), ("scheduling", wt.DWORD),
    ]


class _ExtendedLimits(win.Structure):
    _fields_ = [
        ("basic", _BasicLimits), ("io", win.c_uint64 * 6),
        ("process_memory", win.c_size_t), ("job_memory", win.c_size_t),
        ("peak_process_memory", win.c_size_t), ("peak_job_memory", win.c_size_t),
    ]


class PlayerJob:
    """The kernel closes the player and its engine builders when the shell exits."""

    def __init__(self):
        kernel = win.WinDLL("kernel32", use_last_error=True)
        kernel.CreateJobObjectW.argtypes = [win.c_void_p, wt.LPCWSTR]
        kernel.CreateJobObjectW.restype = wt.HANDLE
        kernel.SetInformationJobObject.argtypes = [wt.HANDLE, win.c_int, win.c_void_p, wt.DWORD]
        kernel.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
        kernel.CloseHandle.argtypes = [wt.HANDLE]
        self.kernel = kernel
        self.handle = kernel.CreateJobObjectW(None, None)
        if not self.handle:
            raise win.WinError(win.get_last_error())
        limits = _ExtendedLimits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(self.handle, 9, win.byref(limits), win.sizeof(limits)):
            error = win.get_last_error()
            self.close()
            raise win.WinError(error)

    def assign(self, process):
        if not self.kernel.AssignProcessToJobObject(self.handle, int(process._handle)):
            raise win.WinError(win.get_last_error())

    def close(self):
        if self.handle:
            self.kernel.CloseHandle(self.handle)
            self.handle = None


class Player:
    def __init__(self, session, screen=None, fullscreen=False):
        self.session = session
        self.config = session / "animejanai.conf"
        self.stats = session / "native-stats.txt"
        self.models, self.rife = native_model_dirs(session)
        self.pipe_name = rf"\\.\pipe\frelio-{uuid.uuid4().hex}"
        self.process = None
        self.ipc = None
        self.job = PlayerJob()
        args = native_args(screen, fullscreen) + [
            "--idle=yes", "--force-window=no", "--input-media-keys=yes",
            f"--input-conf={ASSETS / 'input.conf'}", f"--input-ipc-server={self.pipe_name}",
            f"--vf={self.filter_option()}",
        ]
        try:
            # PyInstaller changes DLL search order for itself. The native player
            # and its builder should resolve their own DLLs from runtime.
            if getattr(sys, "frozen", False):
                win.windll.kernel32.SetDllDirectoryW(None)
            self.process = subprocess.Popen(
                args, cwd=RUNTIME, creationflags=subprocess.CREATE_NO_WINDOW,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            self.job.assign(self.process)
            self.ipc = MpvPipe(self.pipe_name, self.process)
            self.ipc.command("request_log_messages", "warn")
        except BaseException:
            self.close()
            raise

    def filter_option(self, slot=0):
        return filter_option(self.config, self.stats, slot, models=self.models, rife=self.rife)

    def use_slot(self, slot, *, refresh=False, rebuild=False):
        filters = self.ipc.get("vf") or []
        present = any(item.get("label") == "aji" for item in filters)
        if present and rebuild:
            self.ipc.command("vf", "remove", "@aji")
            present = False
        if present:
            self.ipc.command("vf-command", "aji", "slot", str(slot))
        elif slot:
            self.ipc.command("vf", "add", self.filter_option(slot))
        if refresh:
            self.ipc.command("seek", 0, "relative+exact")

    def close(self):
        if self.ipc:
            try:
                self.ipc.command("quit", timeout=0.75)
            except IpcError:
                pass
        if self.process and self.process.poll() is None:
            try:
                self.process.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=3)
        self.job.close()
        if self.ipc:
            self.ipc.close()
