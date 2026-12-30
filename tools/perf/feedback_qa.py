"""Exercise private NV12/P010 output with deterministic mock display feedback.

A bounded FIFO simulates the renderer retaining a few frames. This checks
pixel and timing equivalence, not throughput or actual display latency.
"""
import argparse
from collections import deque
import ctypes as c
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import time
import vapoursynth as vs

sys.path.insert(0, str(Path(__file__).resolve().parent))
from frames import preload, cases


PARALLEL_CASES = ("8bit", "10bit", "5090pro", "1080p", "1440p")


def compare_parallel(args):
    """Give each product setting a fresh VS core, CUDA context and VFG instance."""
    summary = {}
    for case in ([args.case] if args.case else PARALLEL_CASES):
        summary[case] = {}
        for setting in ("single", "dual"):
            out = args.out.with_name(f"{args.out.stem}-{case}-{setting}.json")
            command = [sys.executable, "-B", "-X", "utf8", __file__, "--app", args.app,
                       "--out", out, "--clips", args.clips, "--case", case, "--vfg-parallel", setting]
            if setting == "dual":
                command.extend(["--compare", reference])
            else:
                reference = out
            print(case, setting, flush=True)
            subprocess.run(command, check=True)
            result = json.loads(out.read_bytes())
            summary[case][setting] = result["metrics"]
    args.out.write_text(json.dumps(summary, indent=2), encoding="utf8")


def run(args):
    root = args.app.resolve()
    sys.path.insert(0, str(root))
    from frelio import engine
    from frelio.policy import Policy, DEFAULTS
    from potplayer import pipeline
    if root != engine.ROOT:
        raise ValueError("Use the test package's own runtime")
    dll = engine.DATA / "potplayer/frelio_libaji.dll"
    pipeline.STATE = args.out.parent / (args.out.stem + "-state")
    pipeline.STATE.mkdir(exist_ok=True, parents=True)
    vs.core.std.LoadPlugin(str(dll))
    bridge = c.WinDLL(str(dll))
    acquire, download, release, pulse = (getattr(bridge, 'FrelioGpu'+name)
                                        for name in ('Acquire','Download','Release','Pulse'))
    acquire.argtypes = [c.c_int64, c.POINTER(c.c_uint64), c.POINTER(c.c_uint64), c.c_int, c.c_int, c.c_int]
    release.argtypes = [c.c_int64, c.c_int]
    release.restype = None
    timing = bridge.FrelioGpuTiming
    timing.argtypes = [c.c_int64, c.c_int, c.c_int]
    pulse.argtypes = [c.c_int64, c.c_int]
    download.argtypes = [c.c_int64, c.c_void_p, c.c_int, c.c_int64]

    direct = args.case in ("1080p", "1440p")
    bits = 8 if direct or args.case == "8bit" else 10
    pro = args.case == "5090pro"
    depth = 8 if pro else bits
    rate = Fraction(24) if bits == 8 else Fraction(24000, 1001)
    path = args.clips / ("1080.yuv" if bits == 8 else "1080-10.yuv")
    source = preload(path, 1080, bits, 96 if args.vfg_parallel else 55, rate)
    if args.case == "1440p":
        source = source.resize.Bicubic(width=2560, height=1440)
    doc = Policy(engine.FACTORY_RULES).document
    if direct:
        key = "v60"
        doc["pipelines"] = [dict(id=key, nodes=cases()[key])]
    elif pro:
        key = "rtx5090_pro"  # Exercise the package preset, including depth8 and TemporalFix.
    else:
        key = "bal_v60" if args.vfg_parallel else "bal_v120"
        doc["pipelines"] = [dict(id=key, nodes=cases()[key])]
    options = {**DEFAULTS, "reuse_duplicates": False}
    if args.vfg_parallel:
        options["vfg_parallel"] = args.vfg_parallel
    node, info = pipeline.Runner(doc, root, options, packed=depth).build(source, 60, profile=key)
    stages = info["stages"]
    if (info["pass_through"] or not stages or stages[-1].get("terminal_depth") != depth
            or any(s.get("error") for s in stages)):
        raise ValueError(info)
    if args.vfg_parallel:
        expected = (["depth8"] if pro else []) + (["libaji"] if not direct else []) + ["libaji"]
        if ([s["node"] for s in stages] != expected or
                (not direct and stages[-2].get("upscale") != ("balanced_sharp" if pro else "balanced")) or
                (pro and stages[-2].get("temporalfix") != "s1") or
                stages[-1].get("vfg_parallel") != args.vfg_parallel or
                node.fps != (rate * Fraction(5, 2) if pro else Fraction(60)) or
                node.num_frames != 240):
            raise ValueError(f"Unexpected playback graph: {info}")
    node.std.SetVideoCache(mode=0)
    log = pipeline.STATE / "logs" / info["stages"][-1]["log"]
    fifo = deque()
    ctx, ptr = c.c_uint64(), c.c_uint64()
    width, height = (source.width, source.height) if direct else (3840, 2160)
    pitch = width * (2 if depth == 10 else 1)
    size = pitch * height * 3 // 2
    host = (c.c_ubyte * size)()
    fields = ('SrcId', '_DurationNum', '_DurationDen', '_AbsoluteTime', '_Matrix',
              '_Transfer', '_Primaries', '_Range', '_ChromaLocation', '_SceneChangeNext')
    records = []
    gpu_frames = 0
    def read_one(linear):
        nonlocal gpu_frames
        i, token, digest, props = fifo.popleft()
        if token:
            if not acquire(token, c.byref(ctx), c.byref(ptr), width, height, depth):
                raise ValueError(f'Unable to acquire output {i}')
            try:
                if not download(token,host,pitch,size):
                    raise ValueError(f'Unable to read frame {i}')
                gpu_frames += 1
                digest = hashlib.sha256(host).hexdigest()
                if args.mode:
                    # Emulate a busy renderer without changing the input
                    # timeline. This is a byte-equality test, not a benchmark.
                    if not timing(token, 8333, 6667) and linear:
                        raise ValueError(f'No accepted timing for output {i}')
                    time.sleep(.003)
                    for stage in (2,3):
                        if not pulse(token, stage) and linear:
                            raise ValueError(f'No accepted pulse for output {i}')
            finally:
                release(token,1)
        records.append([i,digest,props])

    jumps = [13, 113, 0, node.num_frames-1, 5] + random.Random(41).sample(range(node.num_frames), 11)
    for indices in [range(node.num_frames), jumps]:
        # After seek, leases from older requests remain readable but the
        # production scheduler deliberately rejects their late notifications.
        linear = indices is not jumps
        for i in indices:
            if len(fifo) >= 9:
                read_one(linear)
            with node.get_frame(i) as frame:
                token = int(frame.props.get('_FrelioGpuOutput', 0))
                digest = None
                if not token:
                    if frame.get_stride(0) != pitch:
                        raise ValueError('Unexpected host pitch')
                    digest = hashlib.sha256(c.string_at(frame.get_read_ptr(0),size)).hexdigest()
                fifo.append((i,token,digest,[frame.props.get(k) for k in fields]))
        while fifo:
            read_one(linear)
    trace = log.read_text(encoding="utf8",errors="replace")
    result = dict(records=records, log=trace)
    if args.vfg_parallel:
        workers = re.search(r"VFG workers (\d+) predicted (\d+) used (\d+) secondary (\d+)", trace)
        if not workers or not gpu_frames or "Native kernels: nvidia_vfg (NVIDIA VFX SDK, High," not in trace:
            raise ValueError(f"Missing GPU terminal or VFG evidence: {trace}")
        active, predicted, used, secondary = map(int, workers.groups())
        dual = args.vfg_parallel == "dual"
        if active != (2 if dual else 1) or bool(secondary) != dual or not (secondary <= used <= predicted):
            raise ValueError(f"Requested {args.vfg_parallel}, got: {trace}")
        if any(any(value is None for value in props[1:4]) for _, _, props in records):
            raise ValueError("Missing frame duration or absolute time")
        result["metrics"] = dict(case=args.case, setting=args.vfg_parallel, input_fps=str(rate),
                                 output_fps=str(node.fps), output_bits=depth, linear=node.num_frames,
                                 seeks=len(jumps), gpu_downloads=gpu_frames, workers=active,
                                 predicted=predicted, used=used, secondary=secondary,
                                 sha256=hashlib.sha256(json.dumps(records).encode()).hexdigest())
    args.out.write_text(json.dumps(result,indent=1),encoding="utf8")
    print(len(records),hashlib.sha256(json.dumps(records).encode()).hexdigest(),trace.splitlines()[-1])
    if args.mode and not re.search(r'deferred [1-9]',trace):
        raise ValueError('No deferred phase measured')
    if args.compare:
        reference = json.loads(args.compare.read_bytes())
        if args.vfg_parallel and (reference["metrics"]["case"] != args.case or
                                  reference["metrics"]["setting"] == args.vfg_parallel):
            raise ValueError("Use the opposite setting on the same VFG case")
        if records != reference["records"]:
            for pos, (actual, expected) in enumerate(zip(records, reference["records"])):
                if actual != expected:
                    raise ValueError(f"Mismatch at request {pos}, output {actual[0]}: "
                                     f"pixels={actual[1] != expected[1]}, metadata={actual[2] != expected[2]}")
            raise ValueError("Different request counts")


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--app',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--clips',type=Path,default=Path('build/perf-lab'))
    p.add_argument('--mode',type=int,choices=(0,3),default=0)
    p.add_argument('--compare',type=Path)
    p.add_argument('--case', choices=PARALLEL_CASES)
    p.add_argument('--vfg-parallel', choices=("compare", "single", "dual"),
                   help="Test vfg_parallel in the production pipeline. compare runs both in fresh processes.")
    args = p.parse_args()
    for key in list(os.environ):
        if key.startswith('FRELIO_'):
            del os.environ[key]
    if args.vfg_parallel == "compare":
        if args.mode or args.compare:
            p.error("The VFG matrix uses its own single-instance baseline without display feedback")
        compare_parallel(args)
    else:
        if args.vfg_parallel:
            if args.mode or not args.case:
                p.error("Use --case with a single VFG setting and omit --mode")
        else:
            if args.case:
                p.error("--case requires --vfg-parallel")
            os.environ.update(FRELIO_SCHEDULE=str(args.mode),FRELIO_MPC_PULSE=str(int(bool(args.mode))),
                              FRELIO_PHASE_AHEAD='1', FRELIO_VFG_DUAL='1', FRELIO_COPY_STREAM='1',
                              FRELIO_VFG_GRAPH='1', FRELIO_SURFACES='1', FRELIO_GPU_ORIGINAL='1')
        run(args)
