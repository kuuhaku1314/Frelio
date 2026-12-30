"""Test one PotPlayer filter stack with real, predecoded YUV420 frames.
Run each build in a fresh process. No player configuration or registration.
"""
import argparse
import ctypes as c
from fractions import Fraction
import gc
import hashlib
import json
import math
from pathlib import Path
import statistics
import sys
import time

import vapoursynth as vs


def cases():
    def motion(fps, model="rife"):
        if model == "rife":
            return dict(node="rife", model="rife425", target_fps=fps, scene=.15)
        return dict(node="vfg", mode=model, target_fps=fps, scene=.15)

    p = dict(node="upscale", model="performance")
    b = dict(node="upscale", model="balanced")
    t = dict(node="temporalfix", model="s1")
    matrix = {"performance": [p], "balanced": [b], "balanced_sharp": [dict(node="upscale", model="balanced_sharp")],
              "temporal": [t],
              "pro": [dict(node="depth8"), dict(node="upscale", model="balanced_sharp"), t, motion(60, "high")],
              "v_low": [motion(60, "low")], "v_medium": [motion(60, "medium")],
              "r_p60": [motion(60), p], "v_p60": [motion(60, "high"), p]}
    for fps in (48, 60, 120):
        for tag, model in (("r", "rife"), ("v", "high")):
            op = motion(fps, model)
            matrix[f"{tag}{fps}"] = [op]
            matrix[f"p_{tag}{fps}"] = [p, op]
            matrix[f"bal_{tag}{fps}"] = [b, op]
            matrix[f"sharp_{tag}{fps}"] = [dict(node="upscale", model="balanced_sharp"), op]
            matrix[f"4k_{tag}{fps}"] = [op]
    return matrix


class Board:
    """NVML total board energy (mJ) and sampled whole-device memory. No clock changes."""
    def __init__(self):
        self.api = c.WinDLL("nvml.dll", winmode=0x800)
        self.device = c.c_void_p()
        if self.api.nvmlInit_v2() or self.api.nvmlDeviceGetHandleByIndex_v2(0, c.byref(self.device)):
            raise RuntimeError("No NVML device 0")

    def energy(self):
        value = c.c_uint64()
        if not self.api.nvmlDeviceGetTotalEnergyConsumption(self.device, c.byref(value)):
            return value.value

    def mib(self):
        value = (c.c_uint64 * 3)()
        if self.api.nvmlDeviceGetMemoryInfo(self.device, value):
            raise RuntimeError("nvmlDeviceGetMemoryInfo failed")
        return value[2] / 2**20


def preload(path, h, bits, count, rate):
    w = h * 16 // 9
    clip = vs.core.std.BlankClip(width=w, height=h, format=vs.YUV420P8 if bits == 8 else vs.YUV420P10,
                                length=count, fpsnum=rate.numerator, fpsden=rate.denominator, keep=True)
    clip = clip.std.SetFrameProps(_Matrix=1, _Transfer=1, _Primaries=1, _Range=0, _ChromaLocation=0)
    frames = []
    with path.open("rb") as stream, clip.get_frame(0) as template:
        for n in range(count):
            f = template.copy()
            for p in range(3):
                width = (w >> bool(p)) * (1 if bits == 8 else 2)
                height = h >> bool(p)
                stride = f.get_stride(p)
                ptr = c.cast(f.get_write_ptr(p), c.c_void_p).value
                if width == stride:
                    width, height = width * height, 1
                for y in range(height):
                    block = (c.c_char * width).from_address(ptr + y * stride)
                    if stream.readinto(block) != width:
                        raise EOFError(f"frame {n} in {path}")
            f.props.update(dict(_AbsoluteTime=float(n / rate), SrcId=n))
            frames.append(f)
    return clip.std.ModifyFrame(clip, lambda n, f: frames[n])


def signature(f):
    pixels = hashlib.sha256()
    for p in range(3):
        w = (f.width >> bool(p)) * f.format.bytes_per_sample
        h = f.height >> bool(p)
        stride = f.get_stride(p)
        ptr = c.cast(f.get_read_ptr(p), c.c_void_p).value
        if w == stride:
            pixels.update((c.c_char * (w*h)).from_address(ptr))
        else:
            for y in range(h):
                pixels.update((c.c_char * w).from_address(ptr + y * stride))
    return [pixels.hexdigest(), *[f.props.get(k) for k in
            ("SrcId", "_AbsoluteTime", "_DurationNum", "_DurationDen", "_ChromaLocation",
             "_Matrix", "_Range", "_Primaries", "_Transfer", "_SceneChangeNext")]]


def stats(samples):
    seq = sorted(samples)
    return dict(mean=statistics.mean(seq), p50=statistics.median(seq),
                p95=seq[math.ceil(len(seq)*.95)-1], p99=seq[math.ceil(len(seq)*.99)-1])


def run(args):
    root = args.app.resolve()
    sys.path.insert(0, str(root))
    from frelio import engine
    from frelio.policy import DEFAULTS, Policy
    from potplayer import pipeline, telemetry
    assert engine.ROOT == root
    if args.aji:
        engine.INFERENCE = pipeline.INFERENCE = args.aji.resolve()
    if args.dll:
        vs.core.std.LoadPlugin(str(args.dll.resolve()))
    path = args.out.resolve()
    state = path.parent / (path.stem + "-state")
    state.mkdir(parents=True, exist_ok=True)
    pipeline.STATE = telemetry.STATE_DIR = state
    if not args.dll:
        vs.core.std.LoadPlugin(str(engine.DATA / "potplayer/frelio_libaji.dll"))
    doc = Policy(engine.FACTORY_RULES).document
    matrix = cases()
    doc["pipelines"] = [dict(id=key, nodes=value) for key,value in matrix.items()]
    board = Board()
    results = {}
    src = None
    for key in args.cases:
        h = 2160 if key.startswith("4k_") else 1080
        if src is None or src.height != h:
            src = preload(args.clips / (str(h) + ("-10" if args.bits == 10 else "") + ".yuv"),
                          h, args.bits, args.warm + args.frames + 5, args.rate)
        tick = time.perf_counter_ns()
        node, info = pipeline.Runner(doc, root, {**DEFAULTS, "reuse_duplicates": args.reuse_duplicates}).build(src,60,profile=key)
        if info["pass_through"] or any(st.get("error") for st in info["stages"]):
            raise RuntimeError(info)
        fps = float(node.fps)
        expected = next((s["target_fps"] for s in matrix[key] if "target_fps" in s), float(src.fps))
        scale = 2 if any(s["node"] == "upscale" for s in matrix[key]) else 1
        if (abs(fps - expected) > .001 or (node.width, node.height) != (src.width*scale, src.height*scale)
                or node.format.bits_per_sample != (8 if key == "pro" else args.bits)):
            raise RuntimeError(f"Unexpected configuration for {key}: {info}")
        start = round(args.warm * node.fps / src.fps)
        count = round(args.frames * node.fps / src.fps)
        for n in range(start):
            with node.get_frame(n):
                pass
        warm_ms = (time.perf_counter_ns() - tick) / 1e6
        peak = board.mib()
        begin = board.energy()
        last = t0 = time.perf_counter_ns()
        samples = []
        for n in range(start,start+count):
            with node.get_frame(n):
                pass
            t = time.perf_counter_ns()
            samples.append((t-last)/1e6)
            last = t
        elapsed = (last-t0)/1e6
        end = board.energy()
        peak = max(peak,board.mib())
        current = telemetry._playback_status(info,1)
        if not current["native_confirmed"]:
            raise RuntimeError(current["libaji_log"])
        log = current["libaji_log"]
        keys = [s for s in ("FP16 TMA", "2 streams", "phase lookahead", "VFG graph: active",
                             "VFG graph: fallback", "VFG graph: warming") if s in log]
        watts = (end-begin)/elapsed if begin is not None and end is not None else None
        if not args.reuse_duplicates and ("Held-frame detection: libaji" in log or "Exact duplicate:" in log):
            raise RuntimeError("Frame reuse unexpectedly enabled")
        result = dict(reuse_duplicates=args.reuse_duplicates, count=count, target=fps, resolution=[node.width,node.height],
                      service_ms=stats(samples), fps=count*1000/elapsed, watts=watts, board_mib=peak,
                      warm_ms=warm_ms, evidence=keys, source_rate=str(src.fps), bits=args.bits)
        if args.raw:
            result["samples_ms"] = samples
        if args.check:
            # Separate verification from timed playback. Include seeks, cut boundaries, and the tail.
            indices = list(range(min(args.check,node.num_frames))) + [1,7,2,9,0,node.num_frames-1,3]
            node.std.SetVideoCache(mode=0)
            checks = []
            for n in indices:
                with node.get_frame(n) as frame:
                    checks.append(signature(frame))
            result["indices"] = indices
            result["checks"] = checks
        print(key, round(result["fps"],2), round(result["service_ms"]["p95"],3),
              round(watts or 0),round(peak),keys,flush=True)
        results[key] = result
        path.write_text(json.dumps(results,indent=1), encoding="utf8")
        del node
        gc.collect()
    board.api.nvmlShutdown()


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reuse-duplicates",action="store_true",help="Reproduce the earlier reuse-on matrix")
    parser.add_argument("--app",type=Path,required=True)
    parser.add_argument("--dll",type=Path)
    parser.add_argument("--aji",type=Path)
    parser.add_argument("--clips",type=Path,default=Path("build/perf-lab"))
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--warm",type=int,default=24)
    parser.add_argument("--frames",type=int,default=88)
    parser.add_argument("--bits",type=int,choices=[8,10],default=8)
    parser.add_argument("--rate",type=Fraction,default=Fraction(24),help="Source rate, e.g. 24000/1001")
    parser.add_argument("--raw",action="store_true",help="Keep individual get_frame times")
    parser.add_argument("--check",type=int,default=0)
    parser.add_argument("cases", choices=cases(),nargs="+")
    params = parser.parse_args()
    if params.warm < 1 or params.frames < 1 or params.check < 0 or params.rate <= 0:
        parser.error("Expected positive warm-up, measured count, source rate and nonnegative checks")
    run(params)
