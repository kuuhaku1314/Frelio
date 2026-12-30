import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from frelio.engine import CudaDevice
from frelio.policy import DEFAULTS

try:
    import vapoursynth as vs
except ImportError:
    vs = None


@unittest.skipUnless(vs and sys.platform == "win32", "Requires VapourSynth on Windows")
class VsrPipelineTest(unittest.TestCase):
    def test_streaming_selects_a_suitable_gpu_and_checks_each_enabled_mode(self):
        from potplayer import pipeline

        turing = CudaDevice("GeForce RTX 2080", (7, 5), 0)
        ampere = CudaDevice("GeForce RTX 3080", (8, 6), 1)
        specs = [{"node": "vsr_deblur"}, {"node": "vsr", "source": "streaming"}]
        runner = pipeline.Runner({"pipelines": [{"id": "watch", "nodes": specs}]}, Path("."), DEFAULTS)
        source = vs.core.std.BlankClip(width=128, height=72, format=vs.YUV420P10, length=2)
        plug = Mock()
        plug.VideoSuperRes.side_effect = lambda clip, **opts: opts["fallback"]
        with (tempfile.TemporaryDirectory() as temp, patch.object(pipeline, "STATE", Path(temp)),
              patch.object(runner, "native_plugin", return_value=plug), patch("frelio.engine.vfx_runtime_available", return_value=True),
              patch("frelio.engine.cuda_devices", return_value=(turing, ampere)) as adapters):
            for quality, mode in ((None, 21), ("ultra", 23)):
                if quality:
                    specs[1]["quality"] = quality
                out, status = runner.build(source, 60, "watch")
                self.assertEqual((out.width, out.height, out.fps, out.format.id), (256, 144, source.fps, vs.YUV420P10))
                deblur, sr = status["stages"]
                self.assertEqual((deblur["device"]["ordinal"], sr["device"]["ordinal"]), (1, 1))
                self.assertEqual((sr["sdk_mode"], plug.VideoSuperRes.call_args.kwargs["quality"]), (mode, mode))
            adapters.return_value = (turing,)
            plug.reset_mock()
            out, status = runner.build(source, 60, "watch")
            deblur, sr = status["stages"]
            self.assertEqual(deblur["device"]["ordinal"], 0)
            self.assertEqual((out.width, out.height), (128, 72))
            self.assertIn("RTX 30", sr["error"])
            self.assertTrue(sr["preflight_blocked"])
            self.assertEqual(plug.VideoSuperRes.call_count, 1)

    def test_unsupported_candidate_does_not_disconnect_format_negotiation(self):
        from potplayer import pipeline

        doc = {"pipelines": [{"id": "watch", "nodes": [{"node": "vsr"}]}]}
        runner = pipeline.Runner(doc, Path("."), DEFAULTS, probe=True)
        candidate = vs.core.std.BlankClip(width=320, height=180, format=vs.YUV420P16)
        gpu = CudaDevice("VSR test", (8, 9))
        with (patch.object(pipeline, "cuda_device", return_value=gpu),
              patch.object(pipeline, "backend_issue", return_value="")):
            out, status = runner.build(candidate, 60, "watch")
        self.assertIs(out, candidate)
        self.assertFalse(status["stages"][0].get("preflight_blocked"))
        self.assertIn("10-bit", status["stages"][0]["error"])

    def test_vsr_follows_order_and_keeps_adjacent_nodes_when_unavailable(self):
        from potplayer import pipeline

        resize = {"node": "resize", "width": 100, "height": 60}
        vsr = {"node": "vsr", "quality": "ultra"}
        doc = {"pipelines": [{"id": "watch", "nodes": [resize, vsr]}]}
        runner = pipeline.Runner(doc, Path("."), DEFAULTS)
        source = vs.core.std.BlankClip(width=200, height=120, format=vs.YUV420P10, length=5)
        source = source.std.SetFrameProps(_Transfer=16, _Matrix=9)
        plug = Mock()
        plug.VideoSuperRes.side_effect = lambda clip, **options: options["fallback"]
        gpu = CudaDevice("VSR test", (7, 5), 1)
        with (tempfile.TemporaryDirectory() as temp, patch.object(pipeline, "STATE", Path(temp)),
              patch.object(runner, "native_plugin", return_value=plug),
              patch.object(pipeline, "cuda_device", return_value=gpu) as select_gpu,
              patch.object(pipeline, "backend_issue", return_value="") as supported):
            output, status = runner.build(source, 60, "watch")
            select_gpu.assert_called_once_with("vsr")
            supported.assert_called_once_with("vsr", gpu)
            self.assertEqual([s["node"] for s in status["stages"]], ["resize", "vsr"])
            self.assertEqual((output.width, output.height, output.fps), (200, 120, source.fps))
            kwargs = plug.VideoSuperRes.call_args.kwargs
            self.assertEqual((kwargs["quality"], kwargs["device"]), (4, 1))
            with output.get_frame(0) as frame:
                self.assertEqual((frame.format.id, frame.props["_Transfer"], frame.props["_Matrix"]), (vs.YUV420P10, 16, 9))

            doc["pipelines"][0]["nodes"] = [vsr, resize]
            output, status = runner.build(source, 60, "watch")
            self.assertEqual([s["node"] for s in status["stages"]], ["vsr", "resize"])
            self.assertEqual((output.width, output.height), (100, 60))
            supported.return_value = "缺少 NVIDIA VSR 运行库"
            output, status = runner.build(source, 60, "watch")
            self.assertTrue(status["stages"][0]["preflight_blocked"])
            self.assertEqual(plug.VideoSuperRes.call_count, 2)
            self.assertEqual((output.width, output.height), (100, 60))

    def test_vsr_sdk_modes_geometry_and_fallback_for_each_node(self):
        from potplayer import pipeline

        # A 1× node before upscaling receives the decoder frame; one after it receives the enlarged frame.
        specs = [{"node": "vsr_denoise"}, {"node": "vsr", "source": "high_bitrate"}, {"node": "vsr_deblur"}]
        doc = {"pipelines": [{"id": "watch", "nodes": specs}]}
        runner = pipeline.Runner(doc, Path("."), DEFAULTS)
        source = vs.core.std.BlankClip(width=128, height=72, format=vs.YUV420P10, length=2)
        source = source.std.SetFrameProps(_Transfer=16, _Matrix=9)
        plug = Mock()
        plug.VideoSuperRes.side_effect = lambda clip, **opts: opts["fallback"].std.SetFrameProps(Mode=opts["quality"])
        gpu = CudaDevice("VSR modes test", (8, 9))
        with (tempfile.TemporaryDirectory() as temp, patch.object(pipeline, "STATE", Path(temp)),
              patch.object(runner, "native_plugin", return_value=plug), patch.object(pipeline, "cuda_device", return_value=gpu),
              patch.object(pipeline, "backend_issue", return_value="")):
            for quality, expected in ((None, [9, 18, 13]), ("low", [8, 16, 12]), ("medium", [9, 17, 13]),
                                      ("high", [10, 18, 14]), ("ultra", [11, 19, 15])):
                if quality:
                    for spec in specs:
                        spec["quality"] = quality
                with self.subTest(quality=quality):
                    plug.reset_mock()
                    output, status = runner.build(source, 60, "watch")
                    stages = status["stages"]
                    self.assertEqual([s["node"] for s in stages], [s["node"] for s in specs])
                    self.assertEqual([s["sdk_mode"] for s in stages], expected)
                    calls = plug.VideoSuperRes.call_args_list
                    self.assertEqual([c.kwargs["quality"] for c in calls], expected)
                    self.assertIs(calls[0].kwargs["fallback"], source)
                    self.assertIs(calls[2].kwargs["fallback"], calls[2].args[0])
                    self.assertEqual([s["output"]["width"] for s in stages], [128, 256, 256])
                    self.assertEqual([s["output"]["height"] for s in stages], [72, 144, 144])
                    self.assertEqual(output.fps, source.fps)
                    self.assertEqual(len({s["log"] for s in stages}), 3)
                    with output.get_frame(0) as frame:
                        self.assertEqual((frame.format.id, frame.props["_Transfer"], frame.props["_Matrix"]),
                                         (vs.YUV420P10, 16, 9))


@unittest.skipUnless(sys.platform == "win32", "Requires Windows telemetry")
class VsrTelemetryTest(unittest.TestCase):
    def test_target_fallback_and_verified_native_output(self):
        from potplayer import telemetry

        source = {"width": 640, "height": 360, "fps": 24}
        target = {**source, "width": 1280, "height": 720}
        stage = {"node": "vsr", "quality": "high", "input": source, "output": target, "log": "vsr.txt"}
        status = {"profile": "watch", "stages": [stage], "input": source, "output": target}
        kernel = "Native kernels: nvidia_vsr (NVIDIA VFX SDK, High, RGBA8)"
        cases = (
            ("Loading NVIDIA VSR High", "pending", "target", "正在准备"),
            ("Loading NVIDIA VSR High\nFallback output: 1280x720", "warming", "ready", "临时常规缩放"),
            ("Native CUDA failed: test error", "unavailable", "unconfirmed", "增强处理失败"),
            ("Native CUDA failed: test error\nFallback output: 1280x720", "fallback", "ready", "常规缩放"),
            (kernel, "pending", "target", "正在准备"),
            ("GPU: GPU test\n" + kernel + "\nNew Video Resolution: 1280x720", "cuda-native", "ready", "NVIDIA VSR High"),
        )
        with patch.object(telemetry, "is_potplayer_alive", return_value=True):
            for log, state, output, label in cases:
                with self.subTest(state=state), patch.object(telemetry, "_native_log", return_value=log):
                    snap = telemetry._playback_status(status, 10.0)
                    self.assertEqual((snap["stages"][0]["state"], snap["output_state"]), (state, output))
                    self.assertIn(label, snap["backend_summary"])
                    self.assertEqual(snap["native_confirmed"], state == "cuda-native")
                    if state in {"unavailable", "fallback"}:
                        self.assertIn("test error", snap["error"])

    def test_modes_require_the_right_kernel_and_report_their_own_fallback(self):
        from potplayer import telemetry

        source = {"width": 640, "height": 360, "fps": 24}
        cases = [
            ("vsr", "high_bitrate", 17, "High Bitrate Medium", 2, "高码率", "常规缩放"),
            ("vsr", "streaming", 21, "Streaming Medium", 2, "串流", "常规缩放"),
            ("vsr_denoise", None, 9, "Denoise Medium", 1, "降噪", "输入直通"),
            ("vsr_deblur", None, 13, "Deblur Medium", 1, "去模糊", "输入直通"),
        ]
        with patch.object(telemetry, "is_potplayer_alive", return_value=True):
            for kind, family, mode, name, scale, label, fallback in cases:
                target = {**source, "width": 640 * scale, "height": 360 * scale}
                size = f"{target['width']}x{target['height']}"
                stage = {"node": kind, "quality": "medium", "sdk_mode": mode, "input": source, "output": target}
                if family:
                    stage["source"] = family
                status = {"profile": "watch", "input": source, "output": target, "stages": [stage]}
                kernel = f"Native kernels: nvidia_vsr (NVIDIA VFX SDK, {name}, RGB10A2)\nNew Video Resolution: {size}"
                for log, state, summary in (
                    (f"Fallback output: {size}", "warming", fallback),
                    (f"Native CUDA failed: test\nFallback output: {size}", "fallback", fallback),
                    (f"{kernel}\nVSR mode: {mode}", "cuda-native", label),
                    (f"{kernel}\nVSR mode: 2", "pending", "正在准备"),
                    (f"{kernel.replace(name, 'Medium')}\nVSR mode: {mode}", "pending", "正在准备"),
                ):
                    with self.subTest(kind=kind, state=state), patch.object(telemetry, "_native_log", return_value=log):
                        snapshot = telemetry._playback_status(status, 10.0)
                        self.assertEqual(snapshot["stages"][0]["state"], state)
                        self.assertIn(label, snapshot["stages"][0]["display_title"])
                        self.assertIn(summary, snapshot["backend_summary"])
