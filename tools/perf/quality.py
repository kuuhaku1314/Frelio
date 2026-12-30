"""Compare complete output sequences and nonlinear requests. Use a fresh VS process per build."""
from pathlib import Path
import argparse
import gc
import json
import sys
import random
import hashlib
import ctypes as c
from fractions import Fraction

import vapoursynth as vs

sys.path.insert(0,str(Path(__file__).resolve().parent))
from frames import cases, preload, signature


def test(args):
    root = args.app.resolve()
    sys.path.insert(0, str(root))
    from frelio import engine
    from frelio.policy import Policy, DEFAULTS
    from potplayer import pipeline, telemetry
    assert engine.ROOT == root
    vs.core.std.LoadPlugin(str(engine.DATA / "potplayer/frelio_libaji.dll"))
    state = args.out.resolve().parent / (args.out.stem + "-state")
    state.mkdir(exist_ok=True, parents=True)
    pipeline.STATE = telemetry.STATE_DIR = state
    matrix = cases()
    doc = Policy(engine.FACTORY_RULES).document
    doc["pipelines"] = [dict(id=k, nodes=v) for k,v in matrix.items()]
    reports = {}
    for case in args.cases:
        h = 2160 if case.startswith("4k_") else 1080
        bits = args.bits
        rate = args.rate
        data = args.clips / (str(h) + ("-10" if bits == 10 else "") + ".yuv")
        src = preload(data, h, bits, args.count, rate)
        # A pair of hard cuts, a long exact hold and one altered chroma sample.
        def edit(n, f):
            if n in (11, 12):
                out = f.copy()
                val = 235 << (bits-8) if n == 11 else 16 << (bits-8)
                ptr = c.cast(out.get_write_ptr(0), c.c_void_p).value
                size = out.height * out.get_stride(0)
                if bits == 8:
                    c.memset(ptr, val, size)
                else:
                    c.memmove(ptr, (val.to_bytes(2, "little") * (size//2)), size)
                return out
            if 23 <= n < 31:
                out = still.copy()
                out.props.update(f.props)
                if n == 28:
                    p = c.cast(out.get_write_ptr(1), c.c_void_p).value
                    c.c_ubyte.from_address(p).value ^= 1
                return out
            return f
        still = src.get_frame(22)
        clip = src.std.ModifyFrame(src, edit)
        node, info = pipeline.Runner(doc, root, {**DEFAULTS, "reuse_duplicates": False} if args.no_reuse else DEFAULTS).build(clip, 60, profile=case)
        if info["pass_through"] or any(s.get("error") for s in info["stages"]):
            raise RuntimeError(info)
        node.std.SetVideoCache(mode=0)
        def get(n):
            with node.get_frame(n) as frame:
                return signature(frame)
        forward = [get(n) for n in range(node.num_frames)]
        jumps = [node.num_frames-1, 0, 1, 8, 7, 8, 10, 5] + random.Random(42).sample(
            range(node.num_frames), min(30, node.num_frames))
        random_frames = [get(n) for n in jumps]
        status = telemetry._playback_status(info, 1)
        if not status["native_confirmed"]:
            raise RuntimeError(status["libaji_log"])
        cuts = sum(x[-1] == 1 for x in forward)
        if not cuts:
            raise ValueError(f"{case} did not mark a scene cut")
        signature_data = [forward, jumps, random_frames]
        checksum = hashlib.sha256(json.dumps(signature_data).encode()).hexdigest()
        reports[case] = dict(sha256=checksum, count=len(forward), jumps=len(jumps), cut_marked=cuts,
                             frames=signature_data, log=status["libaji_log"])
        print(case,len(forward),len(jumps),cuts,checksum[:16],flush=True)
        args.out.write_text(json.dumps(reports, indent=1), encoding="utf8")
        del node,clip,still,src
        gc.collect()


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--app",type=Path,required=True)
    p.add_argument("--clips",type=Path,default=Path("build/perf-lab"))
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--no-reuse",action="store_true")
    p.add_argument("--count",type=int,default=55)
    p.add_argument("--bits",type=int,choices=[8,10],default=8)
    p.add_argument("--rate",type=Fraction,default=Fraction(24))
    p.add_argument("cases",nargs="+",choices=cases())
    options=p.parse_args()
    if options.count<34 or options.rate<=0:
        p.error("Use at least 34 input frames and a positive input rate")
    test(options)
