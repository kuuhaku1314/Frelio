"""Run the paired DirectShow experiment in a private user-supplied PotPlayer copy."""
from pathlib import Path
import argparse
import ctypes
import json
import os
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from potplayer.setup import prepare_filter, FILTER


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("file", type=Path, nargs="?")
    p.add_argument("--profile", choices=("rife", "vfg", "rules"), default="rules")
    p.add_argument("--cpu", action="store_true", help="Use the stock CPU sample path")
    p.add_argument("--no-feedback", action="store_true", help="Run VFG without renderer feedback")
    p.add_argument("--lazy", action="store_true", help="Load the second VFG instance alongside playback")
    p.add_argument("--pace", action="store_true", help="Test bounded VFG submission with 10-bit 4K120")
    p.add_argument("--prepare",action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--silent", action="store_true")
    args = p.parse_args()
    player = ROOT / "lab-player/PotPlayerMini64.exe"
    renderer = ROOT / "renderer/FrelioVideoRenderer64.ax"
    if not all(x.is_file() for x in (player, player.parent/"PotPlayer64.dll", renderer)):
        raise FileNotFoundError("请先放好独立的 lab-player 播放器副本和 renderer 渲染器。")
    if args.file and not args.file.is_file():
        raise FileNotFoundError(args.file)
    if args.prepare:
        rules = ROOT / "config/rules.json"
        doc = json.loads(rules.read_bytes())
        for name in ("vfg", "rife"):
            key = "lab_" + name
            if any(p["id"] == key for p in doc["pipelines"]):
                raise ValueError("This experiment was already prepared")
            motion = dict(node=name, target_fps=120, scene=.15, enabled=True)
            motion.update({"mode":"high"} if name == "vfg" else {"model":"rife425"})
            cond = dict(width_max=1920, height_max=1080, fps_max=24.001,
                        requires_backend="vfg" if name=="vfg" else "animejanai")
            doc["pipelines"].insert(0,dict(id=key, name="5090 · Balanced + "+name.upper()+" 120",
                rules_enabled=True, enabled=name=="rife", rules=[{"enabled":True,"if":cond}],
                nodes=[{"node":"upscale","model":"balanced","enabled":True},motion]))
        rules.write_text(json.dumps(doc,indent=2,ensure_ascii=False),encoding="utf8")
        from frelio.config import read_document
        read_document()
    prepare_filter()
    # Resolve both external filters relative to this directory, including after a move.
    ini = player.with_suffix(".ini")
    template = ROOT / "lab-player.template"
    if not ini.exists():
        body = template.read_text(encoding="utf8")
    else:
        import re
        body = ini.read_text(encoding="utf16")
        for clsid, value in (("B5955464-4567-4A2D-855D-E2A439354DA0", "@FILTER@"),
                             ("719B1B65-4E5C-4D9A-9436-36D172590B2B", "@RENDERER@")):
            blocks = list(re.finditer(r"(?ms)^\[Override\\\d+\]\n.*?(?=^\[|\Z)", body))
            block = next((m for m in blocks if clsid in m.group().upper()), None)
            if not block:
                raise ValueError("测试配置已更改，请备份后移走 lab-player 中的 PotPlayerMini64.ini 再试。")
            content, n = re.subn(r"(?m)^Path=.*$", lambda _: "Path="+value, block.group())
            if n != 1 or "Type=1" not in content:
                raise ValueError("请在独立播放器中确认两个外部滤镜的路径。")
            body = body[:block.start()] + content + body[block.end():]
    body = body.replace("@FILTER@", str(FILTER)).replace("@RENDERER@", str(renderer))
    if not ini.exists() or ini.read_text(encoding="utf16") != body:
        ini.write_text(body, encoding="utf16")
    env = {k:v for k,v in os.environ.items() if not k.startswith("FRELIO_")}
    if not args.cpu and not (ROOT / "stock-mode").exists():
        env.update(FRELIO_PACKED="5", FRELIO_GPU_EARLY="1", FRELIO_GPU_PRIO="1",
                   FRELIO_VFG_GRAPH="1", FRELIO_PHASE_AHEAD="1", FRELIO_VFG_DUAL="1",
                   FRELIO_COPY_STREAM="1", FRELIO_SURFACES="1", FRELIO_RIFE_NATIVE="3",
                   FRELIO_RIFE_KERNEL="3422", FRELIO_MPC_TIMING="1", FRELIO_MPC_FLIP="1",
                   FRELIO_GPU_ORIGINAL="1", FRELIO_MPC_PRECISE="1")
        if args.lazy:
            env["FRELIO_VFG_LAZY"] = "1"
        if args.pace:
            env["FRELIO_VFG_PACE"] = "1"
        elif not args.no_feedback and not args.lazy and args.profile != "rife":
            env.update(FRELIO_MPC_PULSE="1", FRELIO_SCHEDULE="3")
    else:
        env["FRELIO_MPCVR_STOCK"]="1"
    if args.profile != "rules":
        env["FRELIO_POTPLAYER_PROFILE"]="lab_"+args.profile
    command=[str(player),"/new"]
    if args.file:
        command.insert(1,str(args.file.resolve()))
    if args.silent:
        command.append("/volume=0")
    if args.dry_run or args.prepare:
        print(json.dumps(command,ensure_ascii=False))
        return
    process=subprocess.Popen(command,env=env,cwd=player.parent)
    print(process.pid,flush=True)


if __name__=="__main__":
    try:
        main()
    except Exception as e:
        if not sys.stderr:
            ctypes.windll.user32.MessageBoxW(None,str(e),"Frelio 5090",16)
        else:
            raise
