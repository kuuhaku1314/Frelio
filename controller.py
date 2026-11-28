"""Run playback controls and low-frequency telemetry off the UI thread."""

import json
import os
from pathlib import Path
from queue import Empty, Queue
import threading
import time
import uuid

from animejanai import render_slots, stage_backends
from engine import DATA, INFERENCE, RUNTIME, IpcError, Player, atomic_text, native_model_dirs
from policy import MODES, Source


OPTIONS = DATA / "settings.json"
RULES = DATA / "rules.json"
PLAYBACK = ("time-pos", "duration", "pause", "volume", "mute", "fullscreen", "display-fps",
            "display-names", "estimated-vf-fps", "estimated-display-fps", "video-out-params",
            "hwdec-current", "frame-drop-count", "decoder-frame-drop-count", "vo-delayed-frame-count",
            "avsync", "display-sync-active", "vsync-ratio", "video-sync")


class Controller:
    def __init__(self, policy, settings, args):
        self.policy = policy
        self.settings = dict(settings)
        self.args = args
        self.jobs, self.updates = Queue(), Queue()
        self.player = None
        self.source = None
        self.mode = args.mode
        self.title = ""
        self.path = ""
        self.message = ""
        self.warning = ""
        self.failed = False
        self.loaded = False
        self.waiting = False
        self.plan = None
        self.plan_key = None
        self.active_slot = 0
        self.slots = {}
        self.revision = 0
        self.opened_at = 0.0
        self.closed = threading.Event()
        self.stop = threading.Event()
        threading.Thread(target=self.run, daemon=True).start()

    def send(self, action, *args):
        self.jobs.put((action, args))

    def open(self, filename, start=None):
        path = Path(filename).resolve()
        if not path.is_file():
            raise ValueError(f"找不到视频 · {path.name}")
        if self.player is None:
            for required in (RUNTIME / "mpv.exe", INFERENCE / "aji.dll", INFERENCE / "nvinfer_11.dll"):
                if not required.is_file():
                    raise RuntimeError(f"缺少官方播放器组件 · {required.name}")
            session = DATA / "sessions" / uuid.uuid4().hex[:12]
            session.mkdir(parents=True)
            atomic_text(session / "animejanai.conf", render_slots({}))
            screen = self.args.screen if self.args.screen is not None else self.settings["screen"]
            self.player = Player(session, screen, self.args.fullscreen)
            self.player.ipc.command("set_property", "volume", self.settings["volume"])
            if self.args.report_session:
                atomic_text(self.args.report_session, json.dumps({
                    "pipe": self.player.pipe_name, "pid": self.player.process.pid,
                    "session": str(session), "shell_pid": os.getpid(), "seek_hwnd": self.args.seek_hwnd,
                }))
        ipc = self.player.ipc
        self.path = str(path)
        self.title, self.message = path.name, "正在读取视频…"
        self.settings["folder"] = str(path.parent)
        self.warning = ""
        self.opened_at = time.monotonic()
        self.waiting, self.loaded = True, False
        self.mode = self.args.mode
        self.source = self.plan = self.plan_key = None
        self.publish()
        ipc.command("set_property", "pause", True)
        if self.active_slot:
            self.player.use_slot(0)
        self.active_slot = 0
        fields = {"start": str(start)} if start is not None else {}
        ipc.command("loadfile", str(path), "replace", -1, fields)

    def get_source(self):
        ipc = self.player.ipc
        props = ipc.snapshot(("video-params", "display-names", "container-fps", "display-fps"))
        params = props["video-params"] or {}
        width, height, fps = params.get("w"), params.get("h"), props["container-fps"]
        if (not width or not height) and props["display-fps"]:
            tracks = ipc.get("track-list") or []
            track = next((t for t in tracks if t.get("type") == "video" and t.get("selected")), {})
            width, height = track.get("demux-w"), track.get("demux-h")
            fps = fps or track.get("demux-fps")
        if not width or not height:
            return None
        displays = props["display-names"] or []
        return Source(width, height, fps or 0.0, props["display-fps"] or 60.0, displays[0] if displays else "")

    def apply(self, retry=False):
        source = self.source
        if source is None:
            return
        ipc = self.player.ipc
        plan = self.policy.resolve(source, self.mode, self.settings)
        sync = self.settings["sync"]
        target = source.fps * float(plan.ratio)
        cadence = source.refresh / target if target else 0
        if sync == "auto":
            # With mixed refresh on this system, Vulkan's secondary-screen
            # timing sample follows the primary. The audio clock avoids that.
            sync = "display-resample" if source.refresh >= 100 and abs(cadence - round(cadence)) < 0.02 else "audio"
        key = (plan.stages, plan.ratio, sync)
        self.plan = plan
        if key == self.plan_key and not retry:
            return
        rebuild = self.failed or retry
        self.failed = False
        self.warning = ""
        ipc.command("set_property", "video-sync", sync)
        if plan.stages:
            native_model_dirs(self.player.session, plan.stages)
            slot = 2 if self.active_slot == 1 else 1
            self.revision += 1
            self.slots[slot] = (f"Frelio-{self.revision}", plan)
            atomic_text(self.player.config, render_slots(self.slots))
        else:
            slot = 0
        self.player.use_slot(slot, refresh=bool(ipc.get("pause")) and not self.waiting,
                             rebuild=bool(rebuild))
        self.active_slot = slot
        self.plan_key = key

    def command(self, action, args):
        if action == "open":
            self.open(*args)
            return
        if action == "settings":
            self.policy, changes = args
            self.settings.update(changes)
            atomic_text(OPTIONS, json.dumps(self.settings, ensure_ascii=False, indent=2))
            if self.loaded:
                self.apply(retry=True)
            else:
                self.publish()
            return
        if action == "prefs":
            self.settings.update(args[0])
            atomic_text(OPTIONS, json.dumps(self.settings, ensure_ascii=False, indent=2))
            return
        if action == "mode":
            self.mode = args[0]
            if self.loaded:
                self.apply(retry=self.failed)
            else:
                self.publish()
            return
        if self.player is None or not self.loaded:
            return
        ipc = self.player.ipc
        if action == "seek":
            ipc.command("seek", args[0], "absolute+exact")
        elif action in {"pause", "fullscreen", "mute"}:
            ipc.command("cycle", action)
        elif action == "adjust":
            ipc.command("add", "volume", args[0])

    def event(self, event):
        name = event["event"]
        if name == "start-file":
            self.loaded = False
            self.source = self.plan = self.plan_key = None
            self.warning = ""
            if not self.waiting:
                self.mode = self.args.mode
        elif name == "file-loaded":
            ipc = self.player.ipc
            loaded_path = ipc.get("path")
            if loaded_path:
                try:
                    self.path = str(Path(loaded_path).resolve())
                except OSError:
                    self.path = str(loaded_path)
            self.title = ipc.get("media-title") or (Path(self.path).name if self.path else self.title)
            self.loaded = True
            self.message = ""
        elif name == "end-file" and event.get("reason") != "redirect":
            reason = event.get("reason")
            if self.waiting and reason == "stop":
                return
            self.loaded = self.waiting = False
            self.source = self.plan = self.plan_key = None
            self.message = "播放结束" if reason == "eof" else "已停止"
            if reason == "error":
                self.message = f"打开失败 · {event.get('file_error', '请检查视频文件')}"
        elif name in {"shutdown", "disconnected"}:
            self.disconnect()
        elif name == "log-message":
            prefix, text = event["prefix"], event["text"].strip()
            if prefix.split("/")[0] == "animejanai":
                self.warning = text
            if prefix == "vf" and "Disabling filter aji" in text:
                self.failed = True
                self.warning = self.warning or text
        elif name == "client-message":
            parts = event.get("args", [])
            if len(parts) > 1 and parts[0] == "frelio":
                if parts[1] == "mode" and len(parts) == 3 and parts[2] in MODES:
                    self.command("mode", (parts[2],))
                elif parts[1] in {"open", "controls"}:
                    self.updates.put({"action": parts[1]})

    def disconnect(self):
        if self.player:
            self.player.close()
        self.player = self.source = self.plan = self.plan_key = None
        self.loaded = self.waiting = self.failed = False
        self.active_slot = 0
        self.slots.clear()
        self.message = "播放窗口已关闭"

    def stats_text(self):
        if not self.active_slot or self.failed:
            return ""
        try:
            text = self.player.stats.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        token = self.slots[self.active_slot][0]
        return text if text.splitlines() and text.splitlines()[0].endswith(" " + token) else ""

    def publish(self, playback=None):
        stats = self.stats_text() if self.player else ""
        self.updates.put({
            "title": self.title, "path": self.path, "message": self.message, "loaded": self.loaded,
            "warning": self.warning, "failed": self.failed, "source": self.source,
            "mode": self.mode, "plan": self.plan, "stats": stats,
            "backends": stage_backends(self.plan, stats, self.failed),
            "playback": playback or {}, "settings": dict(self.settings),
        })

    def tick(self):
        if not self.player:
            return
        ipc = self.player.ipc
        while self.player:
            try:
                event = ipc.events.get_nowait()
            except Empty:
                break
            self.event(event)
        if not self.player:
            self.publish()
            return
        if not self.loaded:
            self.publish()
            return
        source = self.get_source()
        if source is not None and source != self.source:
            self.source = source
            self.apply()
        if self.waiting and (self.source or time.monotonic() - self.opened_at > 2.5):
            ipc.command("set_property", "pause", False)
            self.waiting = False
        if self.active_slot and "unavailable" in stage_backends(self.plan, self.stats_text(), self.failed):
            self.player.use_slot(0, rebuild=True)
            self.active_slot = 0
            self.failed = True
            self.warning = "模型未启用原生 CUDA 内核。"
        playback = ipc.snapshot(PLAYBACK)
        if playback["volume"] is not None:
            self.settings["volume"] = round(playback["volume"])
        self.publish(playback)

    def run(self):
        next_tick = 0.0
        try:
            while not self.stop.is_set():
                try:
                    action, args = self.jobs.get(timeout=0.04)
                    self.command(action, args)
                    next_tick = 0
                except Empty:
                    pass
                except (OSError, IpcError, TypeError, ValueError, RuntimeError) as error:
                    if action == "open":
                        self.waiting = False
                    self.message = str(error)
                    self.publish()
                if time.monotonic() >= next_tick:
                    try:
                        self.tick()
                    except (IpcError, OSError, ValueError) as error:
                        if self.player and (self.player.ipc.closed or self.player.process.poll() is not None):
                            self.disconnect()
                        self.warning = str(error)
                        self.publish()
                    next_tick = time.monotonic() + (0.10 if self.waiting else 0.65)
        finally:
            try:
                if self.player:
                    self.player.close()
                atomic_text(OPTIONS, json.dumps(self.settings, ensure_ascii=False, indent=2))
            finally:
                self.closed.set()
