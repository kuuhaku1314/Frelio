"""Profile isolated Windows PotPlayer copies with the instrumented DirectShow adapter."""

import argparse
import ctypes as c
from ctypes import wintypes as w
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time


LAB = Path(__file__).resolve().parents[3] / "build/perf-lab/play"
AX = "frelio_vapoursynth_filter_64.ax"
PRIVATE_RENDERER = "freliovideorenderer64.ax"
PRIVATE_CLSID = "{719B1B65-4E5C-4D9A-9436-36D172590B2B}"
USER = c.WinDLL("user32")
USER.SetProcessDpiAwarenessContext.argtypes = [c.c_void_p]
USER.SetProcessDpiAwarenessContext(c.c_void_p(-4))  # PER_MONITOR_AWARE_V2
VISIT = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
USER.EnumWindows.argtypes = [VISIT, w.LPARAM]
USER.GetWindowThreadProcessId.argtypes = [w.HWND, c.POINTER(w.DWORD)]
USER.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, c.c_int]
USER.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
USER.SetWindowPos.argtypes = [w.HWND, w.HWND, c.c_int, c.c_int, c.c_int, c.c_int, w.UINT]
USER.MonitorFromWindow.argtypes = [w.HWND, w.DWORD]
USER.MonitorFromWindow.restype = w.HANDLE
USER.GetMonitorInfoW.argtypes = [w.HANDLE, c.c_void_p]
USER.GetWindowRect.argtypes = [w.HWND, c.POINTER(w.RECT)]
USER.GetForegroundWindow.restype = w.HWND
USER.IsWindowVisible.argtypes = [w.HWND]
USER.IsIconic.argtypes = [w.HWND]
USER.GetAncestor.argtypes = [w.HWND, w.UINT]
USER.GetAncestor.restype = w.HWND
USER.WindowFromPoint.argtypes = [w.POINT]
USER.WindowFromPoint.restype = w.HWND
QPC_FREQ = c.c_longlong()
c.windll.kernel32.QueryPerformanceFrequency(c.byref(QPC_FREQ))


class MonitorInfo(c.Structure):
    _fields_ = [("size", w.DWORD), ("area", w.RECT), ("work", w.RECT),
                ("flags", w.DWORD), ("name", w.WCHAR * 32)]


def window(pid):
    handles = []

    @VISIT
    def visit(hwnd, _):
        owner = w.DWORD()
        USER.GetWindowThreadProcessId(hwnd, c.byref(owner))
        if owner.value == pid:
            name = c.create_unicode_buffer(128)
            USER.GetClassNameW(hwnd, name, len(name))
            if name.value in {"PotPlayer64", "PotPlayer", "PotPlayerMini64"}:
                handles.append(hwnd)
        return True
    USER.EnumWindows(visit, 0)
    return handles[0] if handles else 0


def qpc():
    ticks = c.c_longlong()
    c.windll.kernel32.QueryPerformanceCounter(c.byref(ticks))
    return ticks.value


def metrics(values):
    seq = sorted(values)
    if not seq:
        return None
    return {key: round(seq[round((len(seq)-1)*q)], 4) for key, q in
            (("p50", .50), ("p95", .95), ("p99", .99))} | {"mean": round(sum(seq)/len(seq), 4)}


def rows(text, expression):
    return [tuple(map(int, match)) for match in re.findall(r"@\s*(\d+): " + expression, text)]


def segment(text, fps, warm, length):
    samples = rows(text, r"BENCH render (\d+) (\d+) (\d+) (-?\d+) (-?\d+) (-?\d+) (\d+)")
    start, end = round(warm * fps), round((warm + length) * fps)
    window = [p for p in samples if start <= p[1] <= end]
    if len(window) < 2:
        raise RuntimeError(f"No IQualProp data for output frames {start}..{end}, last {samples[-1:]}")
    first, last = window[0], window[-1]
    duration = (last[7] - first[7]) / QPC_FREQ.value
    if first[1] - start >= 12 or end - last[1] >= 12 or duration <= 0:
        raise RuntimeError(f"Short capture {first[1]}..{last[1]}, expected {start}..{end}")
    drawn, dropped = last[2]-first[2], last[3]-first[3]
    if drawn < 0 or dropped < 0:
        raise RuntimeError("Renderer counters reset within measurement")
    source = {i:t for t,i in rows(text, r"Store source frame:\s+(\d+) at")}
    callback = {i:t for t,i in rows(text, r"Output frame\s+(\d+) is ready")}
    delivered = [(i, s, t) for t, i, s in rows(text, r"Deliver output sample\s+(\d+) from source frame\s+(\d+)")
                 if first[1] <= i <= last[1]]
    lead = [(a/10000, b/10000) for _,i,a,b in rows(text, r"BENCH delivery (\d+) (-?\d+) (-?\d+)")
            if first[1] <= i <= last[1]]
    if [i for i,_,_ in delivered] != list(range(first[1], last[1]+1)):
        raise RuntimeError("Missing delivered sample")
    ts = [(start, stop) for _,i,start,stop in rows(text, r"Output frame: frameNb\s+(\d+) startTime\s+(-?\d+) stopTime\s+(-?\d+)")
          if first[1] <= i <= last[1]]
    if len(ts) != len(delivered):
        raise RuntimeError("Missing timestamps")
    # Estimate when VS finished relative to the graph's reference clock. The
    # delivery timestamp follows the second clock query by one trace write.
    ready_lead = [lead[i-first[1]][1] + (t-callback[i])/1000
                  for i,_,t in delivered if i in callback] if len(delivered) == len(lead) else []
    return dict(drawn=drawn, dropped=dropped, seconds=round(duration, 4),
                renderer_fps=round(drawn/duration, 3), delivered=len(delivered)-1,
                renderer_jitter_ms=last[4], renderer_sync_offset_ms=last[5] if last[5] > -2147483648 else None,
                renderer_sync_dev_ms=last[6], first=first[1], last=last[1],
                timestamp_gaps=sum(prev[1] != curr[0] for prev, curr in zip(ts,ts[1:])),
                timestamp_step_us=metrics([(b-a)/10 for a,b in ts]),
                accepted_intervals_ms=metrics([(b[2]-a[2])/1000 for a,b in zip(delivered,delivered[1:])]),
                source_to_delivery_ms=metrics([(t-source[s])/1000 for i,s,t in delivered if s in source]),
                source_to_ready_ms=metrics([(callback[i]-source[s])/1000 for i,s,_ in delivered
                                            if i in callback and s in source]),
                callback_to_delivery_ms=metrics([(t-callback[i])/1000 for i,_,t in delivered if i in callback]),
                input_convert_ms=metrics([x/1000 for t,_,x in rows(text, r"BENCH input (\d+) (\d+)")
                                         if first[0] <= t <= last[0]]),
                output_convert_ms=metrics([x/1000 for _,i,x in rows(text, r"BENCH output (\d+) (\d+)")
                                          if first[1] <= i <= last[1]]),
                delivery_lead_ms=metrics([a for a,_ in lead]), after_delivery_lead_ms=metrics([b for _,b in lead]),
                ready_lead_ms=metrics(ready_lead), late_when_ready=sum(v < 0 for v in ready_lead),
                renderer_blocked_ms=metrics([a-b for a,b in lead]), late=sum(a < 0 for a,_ in lead),
                first_delivery_qpc=samples[0][7])


def loaded_renderer(proc):
    """Resolve the actual 64-bit renderer module, including COM fallbacks."""
    kernel = c.WinDLL("kernel32", use_last_error=True)
    modules = (w.HMODULE * 2048)()
    used = w.DWORD()
    handle = w.HANDLE(int(proc._handle))
    if not kernel.K32EnumProcessModules(handle, modules, c.sizeof(modules), c.byref(used)):
        raise c.WinError(c.get_last_error())
    paths = set()
    path = c.create_unicode_buffer(32768)
    for module in modules[:used.value // c.sizeof(w.HMODULE)]:
        if kernel.K32GetModuleFileNameExW(handle, w.HMODULE(module), path, len(path)):
            if Path(path.value).name.lower() in {"mpcvideorenderer64.ax", PRIVATE_RENDERER}:
                paths.add(Path(path.value))
    if len(paths) != 1:
        raise RuntimeError(f"Expected exactly one MPCVR module, got {paths}")
    return paths.pop()


def link_lab_binary(src, dst):
    """Only deduplicate read-only binaries in disposable local test packs."""
    p = Path(src).resolve()
    if (p.is_relative_to(LAB.resolve().parent) and p.suffix.lower() in {".dll", ".pyd", ".onnx"}
            and p.name.lower() != "frelio_libaji.dll"):
        try:
            os.link(p, dst)
            return dst
        except OSError:
            pass
    return shutil.copy2(src, dst)


def copy_player(path, out, ax, renderer=None):
    private = renderer and renderer.name.lower() == PRIVATE_RENDERER
    seed = (path / "PotPlayerMini64.ini").read_text(encoding="utf-16")
    blocks = re.findall(r"(?ms)^\[Override\\\d+\]\n(.+?)(?=^\[)", seed)
    # A portable test profile supplies the renderer and codec overrides. Do not import
    # the user's playlist, recent paths, saved window position, or launch settings.
    overrides = []
    for block in blocks:
        if "Disabled=1" in block or "Type=-2" in block:
            continue
        if "B5955464-4567-4A2D-855D-E2A439354DA0" in block.upper():
            block, count = re.subn(r"(?m)^Path=.*$", lambda _: f"Path={ax}", block)
            if count != 1:
                raise ValueError("Test profile must use Frelio as an external filter")
        elif renderer and ("71F080AA-8661-4093-B15E-4F6903E77D0A" in block.upper() or PRIVATE_CLSID in block.upper()):
            if not private and PRIVATE_CLSID in block.upper():
                raise ValueError("Use the MPCVR template for a stock renderer comparison")
            if private:
                block = re.sub(r"(?m)^CLSID=.*$", f"CLSID={PRIVATE_CLSID}", block)
                block = re.sub(r"(?m)^Name=.*$", "Name=Frelio Video Renderer", block)
            block = re.sub(r"(?m)^(?:DisplayName|Path|Type)=.*\n?", "", block)
            block += f"\nPath={renderer.resolve()}\nType=1\n"
        elif not re.search(r"(?m)^Name=(LAV .+|MPC Video Renderer)$", block):
            continue
        overrides.append(f"[Override\\{len(overrides):04d}]\n{block.strip()}\n\n")
    ini = "".join(overrides)
    if str(ax) not in ini or ("Frelio Video Renderer" if private else "MPC Video Renderer") not in ini:
        raise ValueError("Use a portable x64 test profile with MPC Video Renderer, LAV and external Frelio enabled")
    out.mkdir()
    for source in path.iterdir():
        if source.is_file() and source.suffix.lower() in {".dll", ".exe"}:
            shutil.copy2(source, out)
    (out / "PotPlayerMini64.ini").write_text(
        ini + f"[Override\\{len(overrides):04d}]\nType=-2\n\n[Settings]\n"
        "Mute=1\nAudioVolume=0\nVolume=0\nVideoTransformUseMode=2\nPlayScreenSize=0\n"
        "StartScreenSize=0\nD3DFullScreenUi=0\nAutoUpdateStart=0\nCheckAutoUpdate=0\n",
        encoding="utf-16")


def run(args, work):
    pack, player = work / "Frelio", work / "player"
    shutil.copytree(args.pack, pack, ignore=shutil.ignore_patterns("userdata", "logs", "*.ini", "__pycache__", "status.json"),
                    copy_function=link_lab_binary if args.link_binaries else shutil.copy2)
    state = pack / "data/potplayer"
    ax = state / "external-filter" / AX
    shutil.copyfile(args.observer, ax)
    copy_player(args.player, player, ax, args.renderer)
    rules = json.loads((pack / "config/rules.json").read_bytes())
    nodes = json.loads(args.nodes)
    rules.update(models={}, enabled=True, active_pipeline="probe", pipelines=[{"id":"probe","name":"Bench","nodes":nodes}])
    (pack / "userdata").mkdir()
    (pack / "userdata/settings.json").write_text(
        json.dumps({"reuse_duplicates": args.reuse_duplicates, "gpu_delivery": not getattr(args, "cpu_delivery", False),
                    "vfg_parallel": getattr(args, "vfg_parallel", "auto")}), encoding="utf-8")
    (pack / "userdata/rules.json").write_text(json.dumps(rules), encoding="utf-8")
    log = work / "frames.log"
    vs = pack / "runtime/vapoursynth/Lib/site-packages/vapoursynth/vsscript.dll"
    ax.with_name("frelio_vapoursynth_filter.ini").write_text(
        f"ScriptFile={pack/'potplayer/frelio.vpy'}\nVSScriptPath={vs}\nRemoteControl=false\nLogFile={log}\n",
        encoding="utf-8")
    si = subprocess.STARTUPINFO()
    si.dwFlags = subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0 if args.hidden else 4
    begin = qpc()
    proc = subprocess.Popen([player/"PotPlayerMini64.exe", args.video.resolve(), "/new", "/volume=0"], cwd=player,
                            startupinfo=si, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1",
                                                    FRELIO_MPC_TRACE=str(work / "mpcvr.csv")))
    renderer = None
    fullscreen_sent = False
    hwnd = 0
    seek_sent = 0
    displays = set()
    windows = []
    seen = set()
    try:
        deadline = time.monotonic() + args.seconds + args.warmup + 20
        placed = args.hidden
        while proc.poll() is None and time.monotonic() < deadline:
            time.sleep(.06)
            if not hwnd:
                hwnd = window(proc.pid)
            if not hwnd or not log.exists():
                continue
            bounds = w.RECT()
            USER.GetWindowRect(hwnd, c.byref(bounds))
            if not placed:
                placed = USER.SetWindowPos(hwnd, 0, args.x, args.y, args.window_width, args.window_height, 0x14)
                USER.GetWindowRect(hwnd, c.byref(bounds))
            monitor = MonitorInfo(size=c.sizeof(MonitorInfo))
            if USER.GetMonitorInfoW(USER.MonitorFromWindow(hwnd, 2), c.byref(monitor)):
                displays.add(monitor.name)
                on_screen = monitor.area.left <= bounds.left and bounds.right <= monitor.area.right and (
                    monitor.area.top <= bounds.top and bounds.bottom <= monitor.area.bottom)
                point = w.POINT((bounds.left+bounds.right)//2, (bounds.top+bounds.bottom)//2)
                windows.append((bounds.left, bounds.top, bounds.right, bounds.bottom,
                                on_screen and bool(USER.IsWindowVisible(hwnd)) and not USER.IsIconic(hwnd),
                                USER.GetAncestor(USER.WindowFromPoint(point),2) == hwnd,
                                USER.GetForegroundWindow()==hwnd))
            with log.open("rb") as f:
                f.seek(max(0,log.stat().st_size-65536))
                matches = re.findall(rb"BENCH render (\d+) ", f.read())
            if not matches:
                continue
            current = int(matches[-1])
            if renderer is None and current >= 6:
                renderer = loaded_renderer(proc)
                if args.renderer and not renderer.samefile(args.renderer):
                    raise RuntimeError(f"Requested {args.renderer}, loaded {renderer}")
            if args.fullscreen and not fullscreen_sent and current >= args.fps // 2:
                if not USER.PostMessageW(hwnd, 0x100, 0x0D, 0x001C0001):
                    raise RuntimeError("Could not send Enter to the test player")
                USER.PostMessageW(hwnd, 0x101, 0x0D, 0xC01C0001)
                fullscreen_sent = True
            if not seek_sent:
                if current >= round((args.warmup+args.seconds)*args.fps):
                    if args.seek is None:
                        break
                    seek_sent = qpc()
                    if not USER.PostMessageW(hwnd,0x400,0x5005,round(args.seek*1000)):
                        raise RuntimeError("Failed to post seek to test player")
            elif (qpc()-seek_sent)/QPC_FREQ.value >= 1 and args.fps*1.5 <= current < args.fps*3:
                break
            if (state/"status.json").is_file():
                try:
                    status = json.loads((state/"status.json").read_bytes())
                except (FileNotFoundError, PermissionError, json.JSONDecodeError):
                    # A seek can replace status.json between stat and open on Windows.
                    # The post-exit checks still require a complete, matching snapshot.
                    continue
                if status.get("pid") == proc.pid:
                    for stage in status["stages"]:
                        if stage.get("error"):
                            raise RuntimeError(stage["error"])
                        path = state / "logs" / stage.get("log", "none")
                        if path.is_file():
                            data = path.read_text(encoding="utf-8",errors="replace")
                            if "Native CUDA failed:" in data:
                                raise RuntimeError(data)
                            if stage["node"] == "rifecpp":
                                live = json.loads(data)
                                if not live.get("new_frames") or live.get("processor") or live.get("left_out"):
                                    raise RuntimeError(f"Vulkan interpolation unavailable or throttled: {live}")
                                if live.get("device") and live.get("level"):
                                    seen.add(path.name)
                                    (work / "rifecpp.json").write_text(data, encoding="utf-8")
                            if "native kernels:" in data or "Native kernels:" in data:
                                seen.add(path.name)
        else:
            raise RuntimeError(f"Timeout or early exit {proc.poll()}. Inspect {log}")
    finally:
        stop = qpc()
        if proc.poll() is None:
            hwnd = hwnd or window(proc.pid)
            if hwnd:
                USER.PostMessageW(hwnd, 0x10, 0, 0)
            try:
                proc.wait(8)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(5)
                raise
        exit_ms = 1000*(qpc()-stop)/QPC_FREQ.value
    if proc.returncode:
        raise RuntimeError(f"Player exited abnormally: {proc.returncode}")
    text = log.read_text(encoding="utf-8",errors="replace")
    if "Fallback by reusing" in text or "Fail to generate" in text:
        raise RuntimeError("Native frame processing failed")
    status = json.loads((state/"status.json").read_bytes())
    if status.get("pid") != proc.pid or status.get("profile") != "probe" or not seen:
        raise RuntimeError("Requested profile or native kernels not confirmed")
    if not status.get("video") or not Path(status["video"]).samefile(args.video):
        raise RuntimeError("The filter did not load the specified test clip")
    for stage in status["stages"]:
        if stage.get("error"):
            raise RuntimeError(stage["error"])
        if stage.get("log"):
            if stage["node"] == "rifecpp":
                # The plugin removes its transient status on shutdown.
                if stage["log"] not in seen:
                    raise RuntimeError("The Vulkan device and active level were not confirmed")
                continue
            log_text = (state / "logs" / stage["log"]).read_text(encoding="utf-8", errors="replace")
            if not args.reuse_duplicates and ("Held-frame detection: libaji" in log_text or "Exact duplicate:" in log_text):
                raise RuntimeError("Frame reuse unexpectedly enabled")
            if ("Native CUDA failed:" in log_text or
                    log_text.lower().count("native kernels:") < max(1,len(stage.get("models",[])))):
                raise RuntimeError("Missing native confirmation for stage: " + log_text)
    if abs(status["output"]["fps"]-args.fps) > .01 or status["output"]["width"] != args.width:
        raise RuntimeError(f"Wrong format {status['output']}")
    if getattr(args, "cpu_delivery", False) and any(s.get("terminal_depth") for s in status["stages"]):
        raise RuntimeError("CPU control unexpectedly negotiated GPU delivery")
    filters = list(dict.fromkeys(re.findall(r"Filter in graph: ([^\n]+)",text)))
    expected = "Frelio Video Renderer" if renderer.name.lower() == PRIVATE_RENDERER else "MPC Video Renderer"
    if not {"LAV Video Decoder", expected}.issubset(filters):
        raise RuntimeError(f"Unexpected DirectShow graph {filters}")
    segments = [s for s in text.split("FrameHandler finish EndFlush()") if "BENCH render 0 " in s]
    result = segment(segments[0], args.fps, args.warmup, args.seconds)
    result["launch_to_first_delivery_ms"] = 1000*(result.pop("first_delivery_qpc")-begin)/QPC_FREQ.value
    if args.seek is not None:
        if len(segments) < 2:
            raise RuntimeError("Seek did not flush and restart delivery")
        post = segment(segments[-1], args.fps, .5, 1)
        result["seek_ms"] = 1000*(post.pop("first_delivery_qpc")-seek_sent)/QPC_FREQ.value
        result["after_seek"] = post
    result.update(reuse_duplicates=args.reuse_duplicates, pid=proc.pid, qpc_hz=QPC_FREQ.value, launch_qpc=begin,
                  renderer=str(renderer), renderer_sha256=hashlib.sha256(renderer.read_bytes()).hexdigest(),
                  nodes=nodes, filters=filters, clocks=list(set(re.findall(r"BENCH clock ([^\n]+)",text))),
                  sample_interfaces=list(set(re.findall(r"BENCH sample ([^\n]+)",text))),
                  input=status["input"], output=status["output"], screens=sorted(displays), hidden=args.hidden,
                  exit_ms=exit_ms, player_exit=proc.returncode, kernel_logs=sorted(seen),
                  bridge_sha256=hashlib.sha256((state/"frelio_libaji.dll").read_bytes()).hexdigest())
    if windows:
        settled = windows[len(windows)//4:]
        result["window"] = dict(rects=sorted(set(item[:4] for item in settled)),
                                visible=sum(i[4] for i in settled)/len(settled),
                                center_uncovered=sum(i[5] for i in settled)/len(settled),
                                foreground=sum(i[6] for i in settled)/len(settled))
    (work/"result.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--pack",type=Path,required=True,help="Extracted clean Frelio release directory")
    parser.add_argument("--player",type=Path,required=True,help="Portable PotPlayer test directory with x64 INI")
    parser.add_argument("--observer",type=Path,default=LAB.parents[1]/"native/instrumented/observer.ax")
    parser.add_argument("--vfg-parallel", choices=("auto", "single", "dual"), default="auto")
    parser.add_argument("--reuse-duplicates", action="store_true", help="For comparisons against earlier reuse-on runs")
    parser.add_argument("--renderer",type=Path,help="MpcVideoRenderer64.ax or FrelioVideoRenderer64.ax in the isolated player")
    parser.add_argument("--cpu-delivery",action="store_true",help="Disable GPU handoff in the disposable copy")
    parser.add_argument("--link-binaries",action="store_true",help="Hard link static binaries in a disposable perf-lab pack")
    parser.add_argument("--video",type=Path,required=True,help="A test clip with a silent audio track")
    parser.add_argument("--nodes",required=True,help="JSON array of Frelio nodes")
    parser.add_argument("--fps",type=int,default=60)
    parser.add_argument("--width",type=int,default=3840)
    parser.add_argument("--x",type=int,default=70)
    parser.add_argument("--y",type=int,default=80)
    parser.add_argument("--window-width",type=int,default=640)
    parser.add_argument("--window-height",type=int,default=380)
    parser.add_argument("--fullscreen",action="store_true",help="Send Enter to the isolated player after startup")
    parser.add_argument("--hidden",action="store_true")
    parser.add_argument("--seek",type=float,help="Seek in seconds after the measured window")
    parser.add_argument("--seconds",type=float,default=4)
    parser.add_argument("--warmup",type=float,default=2)
    args = parser.parse_args()
    LAB.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(dir=LAB,prefix="pot-"))
    print(work,flush=True)
    record = run(args,work)
    print(json.dumps(record,ensure_ascii=False))
