"""RIFE on Vulkan is a PotPlayer node of its own, for machines without a CUDA device."""

import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from fractions import Fraction
from unittest.mock import patch

from frelio import engine
from frelio.policy import DEFAULTS, FACTORY_RULES, Policy, nodes_for_player, select_pipeline

try:
    import vapoursynth as vs
except ImportError:
    vs = None

# Another build of the plugin, for example rifecpp.so of the Linux package. Its folder models/ is beside it.
PLUGIN = Path(os.environ.get("FRELIO_RIFECPP", engine.RIFECPP))
HAS_RUNTIME = PLUGIN.is_file() and (engine.DATA / "potplayer" / "frelio_libaji.dll").is_file()


class RifeCppPolicyTest(unittest.TestCase):
    def setUp(self):
        self.policy = Policy(FACTORY_RULES)

    def test_factory_rules_use_vulkan_only_where_cuda_is_missing(self):
        source = dict(width=1920, height=1080)
        for player, fps, missing, profile in (
            ("potplayer", 24, {"vfg", "animejanai"}, "rife_vulkan"), ("potplayer", 24, {"vfg"}, "both_rife"),
            ("potplayer", 24, set(), "both"), ("potplayer", 50, {"vfg", "animejanai"}, "rife_vulkan"),
            ("mpv", 24, {"vfg", "animejanai"}, None), ("potplayer", 24, {"vfg", "animejanai", "rifecpp"}, None),
        ):
            with (self.subTest(player=player, fps=fps, missing=missing),
                  patch("frelio.policy.backend_issue", side_effect=lambda kind: "不可用" if kind in missing else "")):
                pipe, _ = select_pipeline(self.policy.document, player=player, fps=fps, **source)
                self.assertEqual(pipe and pipe["id"], profile)

    def test_node_is_exclusive_with_other_interpolation_and_validates_its_level(self):
        pipe = self.policy.pipelines[0]
        node = {"node": "rifecpp", "target_fps": 60}
        pipe["nodes"] = [{"node": "rife", "player": "mpv"}, node]
        self.policy.validate()
        self.assertEqual(nodes_for_player(pipe, "potplayer"), [node])
        self.assertNotIn(node, nodes_for_player(pipe, "mpv"))
        pipe["nodes"][0]["player"] = "all"
        with self.assertRaisesRegex(ValueError, "只能启用一个插帧节点"):
            self.policy.validate()
        pipe["nodes"] = [node]
        for invalid in ("fast", None, 1):
            node["level"] = invalid
            with self.subTest(level=invalid), self.assertRaisesRegex(ValueError, "smooth"):
                self.policy.validate()


class RifeCppStatusTest(unittest.TestCase):
    def snapshot(self, log, mixed=False):
        from potplayer import telemetry

        stream = {"width": 1920, "height": 1080, "fps": 24}
        stage = {"node": "rifecpp", "backend": "rife.cpp", "input": stream, "output": stream, "log": "rifecpp-1.txt"}
        status = {"profile": "rife_vulkan", "stages": [stage], "input": stream, "output": stream}
        if mixed:
            status["stages"].insert(0, {"node": "libaji", "models": [
                {"kind": "upscale", "kernel": "model", "label": "AnimeJaNai"}]})
        cuda = "GPU: NVIDIA\n1. Applied Model: model; New Video Resolution: 3840x2160\n   native kernels: ok"
        with patch.object(telemetry, "_native_log", side_effect=lambda e: cuda if e["node"] == "libaji" else log):
            return telemetry._playback_status(status, 1)

    def test_page_names_the_card_the_level_and_the_time_of_a_new_frame(self):
        live = self.snapshot('{"new_frames": true, "level": "720/3", "mean_ms": 5.18, "device": "AMD Radeon 780M"}')
        self.assertEqual(live["stages"][0]["display_title"], "RIFE Vulkan · 720/3 · 5.2 ms")
        self.assertEqual((live["gpu"], live["backend_summary"], live["error"]), ("AMD Radeon 780M", "RIFE Vulkan", ""))
        self.assertEqual(self.snapshot("")["stages"][0]["display_title"], "RIFE Vulkan · 正在准备")

    def test_waiting_and_degradation_are_visible(self):
        for line in ("", "{", "{}", "null"):
            self.assertEqual(self.snapshot(line)["output_state"], "target")
        data = dict(new_frames=True, level="720/3", mean_ms=2, device="AMD")
        mixed = self.snapshot(json.dumps(data), mixed=True)
        self.assertEqual(mixed["backend_summary"], "CUDA + RIFE Vulkan")
        self.assertEqual(mixed["gpu"], "NVIDIA + AMD")
        limited = self.snapshot(json.dumps(dict(data, left_out=3, processor=True)))
        self.assertIn("CPU", limited["backend_summary"])
        self.assertIn("跳过 3", limited["stages"][0]["display_title"])
        self.assertEqual(limited["output_state"], "target")

    def test_invalid_live_metrics_do_not_confirm_the_backend(self):
        fields = dict(new_frames=True, level="720/3", mean_ms=1.5, device="GPU")
        for key, value in (("mean_ms", True), ("left_out", True), ("level", 2),
                           ("processor", "false"), ("device", ""), ("mean_ms", float("inf"))):
            with self.subTest(key=key):
                status = self.snapshot(json.dumps({**fields, key: value}))
                self.assertEqual(status["output_state"], "target")

    def test_last_log_only_belongs_to_the_same_potplayer_graph(self):
        from potplayer import telemetry
        session = telemetry.VulkanSession()
        live = json.dumps(dict(new_frames=True, level="720/3", mean_ms=2, device="GPU", left_out=4))
        stream = {"width": 1920, "height": 1080, "fps": 24}
        stage = dict(node="rifecpp", log="first.txt", input=stream, output=stream)
        raw = dict(pid=21, profile="watch", stages=[stage], input=stream, output=stream)
        with (tempfile.TemporaryDirectory() as tmp,
              patch.object(telemetry, "STATE_DIR", Path(tmp)),
              patch.object(telemetry, "STATUS_FILE", Path(tmp) / "status.json"),
              patch.object(telemetry, "filter_status", return_value=(True, "")),
              patch.object(telemetry, "is_potplayer_alive", return_value=True)):
            log = Path(tmp) / "logs" / stage["log"]
            log.parent.mkdir()
            telemetry.STATUS_FILE.write_text(json.dumps(raw))
            log.write_text(live)
            self.assertTrue(telemetry.read_snapshot(session)["running"])
            log.write_text("{")
            self.assertTrue(telemetry.read_snapshot(session)["running"])
            log.unlink()
            ended = telemetry.read_snapshot(session)
            self.assertFalse(ended["running"])
            self.assertTrue(ended["rifecpp_ended"])
            self.assertEqual(ended["rifecpp_log"], live)
            stage["log"] = "second.txt"
            telemetry.STATUS_FILE.write_text(json.dumps(raw))
            preparing = telemetry.read_snapshot(session)
            self.assertTrue(preparing["running"])
            self.assertFalse(preparing["rifecpp_log"])

    def test_page_tells_why_new_frames_have_stopped(self):
        failed = self.snapshot('{"new_frames": false, "error": "device lost"}')
        self.assertEqual((failed["backend_summary"], failed["output_state"]), ("增强处理失败", "unconfirmed"))
        self.assertIn("device lost", failed["error"])


def bar_position(clip, n):
    """Centre of the bright bar in the middle row."""
    with clip.get_frame(n) as frame:
        dark = 1 << (frame.format.bits_per_sample - 2)
        row = [max(0, frame[0][frame.height // 2, x] - dark - dark // 8) for x in range(frame.width)]
    return sum(x * value for x, value in enumerate(row)) / sum(row)


@unittest.skipUnless(vs is not None, "Requires VapourSynth")
class RifeCppPlaybackTest(unittest.TestCase):
    def build(self, clip, *after, probe=False, **options):
        from potplayer import pipeline

        document = {"pipelines": [{"id": "watch", "nodes": [{"node": "rifecpp", **options}, *after]}]}
        return pipeline.Runner(document, Path("."), DEFAULTS, probe=probe).build(clip, 60)

    def test_missing_plugin_leaves_the_clip_to_the_next_node(self):
        clip = vs.core.std.BlankClip(width=96, height=64, format=vs.YUV420P8, fpsnum=24, fpsden=1)
        with patch.object(engine, "RIFECPP", Path("missing/rifecpp.dll")):
            out, status = self.build(clip, {"node": "crop", "left": 2})
        self.assertEqual((out.width, out.fps), (94, clip.fps))
        self.assertIn("rifecpp.dll", status["stages"][0]["error"])

    @unittest.skipUnless(PLUGIN.is_file(), "Requires the rife.cpp plugin")
    def test_missing_retime_bridge_cannot_advertise_interpolated_rate(self):
        src = vs.core.std.BlankClip(width=96, height=64, format=vs.YUV420P8, fpsnum=24, fpsden=1)
        with (tempfile.TemporaryDirectory() as tmp, patch.object(engine, "DATA", Path(tmp)),
              patch.object(engine, "RIFECPP", PLUGIN), patch.object(engine, "vulkan_devices") as devices):
            for probe in (True, False):
                out, status = self.build(src, probe=probe, target_fps=60)
                self.assertEqual(out.fps, src.fps)
                self.assertIn("frelio_libaji.dll", status["stages"][0]["error"])
            devices.assert_not_called()

    @unittest.skipUnless(HAS_RUNTIME, "Requires rife.cpp and the Frelio bridge")
    def test_directshow_long_stream_without_cuda(self):
        from potplayer import pipeline
        length = 10_810_800
        src = vs.core.std.BlankClip(width=256, height=128, format=vs.YUV420P8, length=length,
                                   fpsnum=10_000_000, fpsden=417083)
        with (tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp,
              patch.object(pipeline, "STATE", Path(tmp)), patch.object(engine, "RIFECPP", PLUGIN),
              patch.object(engine, "cuda_devices", return_value=()),
              patch.object(pipeline, "cuda_device", return_value=None)):
            out, status = self.build(src, target_fps=120)
            self.assertNotIn("error", status["stages"][0])
            self.assertGreater(out.fps.numerator, 2**31)
            ratio = out.fps / src.fps
            self.assertEqual(out.num_frames, -(-length * ratio.numerator // ratio.denominator))
            with out.get_frame(22) as f:
                self.assertAlmostEqual(f.props["_DurationNum"] / f.props["_DurationDen"], 1/120, delta=1e-7)

    def test_no_vulkan_device_is_not_ready(self):
        with patch.object(engine, "rifecpp_plugin") as plugin:
            plugin.return_value.Devices.return_value = []
            names, issue = engine.vulkan_devices.__wrapped__(PLUGIN)
            self.assertFalse(names)
            self.assertIn("Vulkan", issue)

    @unittest.skipUnless(HAS_RUNTIME, "Requires rife.cpp and the Frelio bridge")
    def test_directshow_timestamps_cover_ntsc_vfr_and_the_tail(self):
        from potplayer import pipeline
        clock = 10_000_000
        lengths = [417083, 417084, 417083] * 16
        lengths[24] *= 4
        pts = [0]
        for v in lengths:
            pts.append(pts[-1] + v)

        def stamp(n, f):
            out = f.copy()
            dt = Fraction(lengths[n], clock)
            out.props.update(dict(_AbsoluteTime=pts[n] / clock, _DurationNum=dt.numerator,
                                  _DurationDen=dt.denominator, AVSF_SourceFrameNb=n))
            return out

        with (tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as state,
              patch.object(pipeline, "STATE", Path(state)), patch.object(engine, "RIFECPP", PLUGIN)):
            for fmt in (vs.YUV420P8, vs.YUV420P10):
                source = vs.core.std.BlankClip(width=320, height=180, format=fmt,
                                               length=len(lengths), fpsnum=clock, fpsden=417083)
                source = source.std.ModifyFrame(source, stamp)
                for options in (dict(target_fps=60), dict(target_fps=120), dict(max_fps=60), dict(factor=2.5)):
                    out, status = self.build(source, **options)
                    self.assertNotIn("error", status["stages"][0])
                    probe, _ = self.build(source, probe=True, **options)
                    self.assertEqual(probe.fps, out.fps)
                    self.assertGreater(out.fps, source.fps)
                    elapsed = 0
                    for n in range(out.num_frames):
                        pos = n * source.fps / out.fps
                        i = int(pos)
                        with out.get_frame(n) as f:
                            self.assertEqual(f.props["AVSF_SourceFrameNb"], i)
                            self.assertLessEqual(abs(elapsed - pts[i] - (pos - i) * lengths[i]), 0.5)
                            dt = Fraction(f.props["_DurationNum"], f.props["_DurationDen"]) * clock
                            self.assertGreater(dt, 0)
                            self.assertEqual(dt.denominator, 1)
                            elapsed += dt
                    self.assertEqual(elapsed, pts[-1])

    @unittest.skipUnless(HAS_RUNTIME, "Requires rife.cpp and the Frelio bridge")
    def test_new_frames_keep_format_colour_and_playing_time(self):
        from potplayer import pipeline

        with (tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as state, patch.object(pipeline, "STATE", Path(state)),
              patch.object(engine, "RIFECPP", PLUGIN)):
            for fmt in (vs.YUV420P8, vs.YUV420P10):
                bright = 1 << (vs.core.get_video_format(fmt).bits_per_sample - 1)
                black = vs.core.std.BlankClip(width=256, height=128, format=fmt, length=6, fpsnum=24000, fpsden=1001,
                                              color=[bright // 2, bright, bright])
                # A bar that moves 8 pixels per frame.
                bar = black.std.BlankClip(width=32, color=[bright, bright, bright])
                clip = vs.core.std.Splice([
                    vs.core.std.StackHorizontal([black.std.CropAbs(64 + 8 * n, 128), bar,
                                                 black.std.CropAbs(160 - 8 * n, 128)])[n] for n in range(6)])
                clip = clip.std.SetFrameProps(_Matrix=1, _Transfer=1, _Primaries=1, TestTag=7)
                with self.subTest(format=clip.format.name):
                    probed, _ = self.build(clip, factor=2.5, probe=True)
                    out, status = self.build(clip, factor=2.5)
                    self.assertNotIn("error", status["stages"][0])
                    self.assertEqual((out.format.id, out.width, out.height, out.num_frames), (clip.format.id, 256, 128, 15))
                    self.assertEqual((probed.format.id, probed.fps), (out.format.id, out.fps))
                    self.assertEqual(out.fps, clip.fps * 5 / 2)
                    # Playback goes on while the network is made ready, so new frames start a little later.
                    deadline = time.monotonic() + 60
                    while bar_position(out, 1) == bar_position(clip, 0) and time.monotonic() < deadline:
                        time.sleep(0.2)
                        out, status = self.build(clip, factor=2.5)
                    self.assertAlmostEqual(bar_position(out, 1), bar_position(clip, 0) + 0.4 * 8, delta=1.5)
                    live = json.loads((Path(state) / "logs" / status["stages"][0]["log"]).read_text(encoding="utf-8"))
                    self.assertTrue(live["new_frames"] and live["device"] and live["level"], live)
                    seconds = 0
                    for frame in out.frames():
                        seconds += frame.props["_DurationNum"] / frame.props["_DurationDen"]
                        self.assertEqual((frame.props["_Matrix"], frame.props["TestTag"]), (1, 7))
                    self.assertAlmostEqual(seconds, 6 * 1001 / 24000, places=6)

    @unittest.skipUnless(PLUGIN.is_file(), "Requires the rife.cpp plugin")
    def test_source_that_is_fast_enough_passes_through(self):
        clip = vs.core.std.BlankClip(width=256, height=128, format=vs.YUV420P8, fpsnum=60, fpsden=1)
        with patch.object(engine, "RIFECPP", PLUGIN):
            out, status = self.build(clip, target_fps=60)
        self.assertIs(out, clip)
        self.assertEqual(status["stages"], [])


if __name__ == "__main__":
    unittest.main()
