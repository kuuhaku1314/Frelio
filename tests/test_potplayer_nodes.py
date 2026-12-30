"""A local node that cannot run should leave a usable clip for the next node."""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from frelio.policy import DEFAULTS

try:
    import vapoursynth as vs
except ImportError:
    vs = None


@unittest.skipUnless(vs is not None and sys.platform == "win32", "Requires VapourSynth on Windows")
class PotPlayerNodeTest(unittest.TestCase):
    def test_broken_personal_rules_pass_through_and_recover_on_next_open(self):
        from potplayer import pipeline, telemetry

        clip = vs.core.std.BlankClip(width=96, height=64, format=vs.YUV420P8)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rules.json"
            path.write_bytes(b'{"pipelines":')
            out, status = pipeline.run(clip, config=path)
            self.assertIs(out, clip)
            self.assertTrue(status["disconnect"])
            self.assertTrue(telemetry._playback_status(status, 0)["error"])
            self.assertEqual(path.read_bytes(), b'{"pipelines":')
            path.write_text(json.dumps({"schema_version": 4, "pipelines": [
                {"id": "watch", "nodes": [{"node": "crop", "left": 2}]}]}), encoding="utf-8")
            fixed, status = pipeline.run(clip, config=path)
            self.assertEqual(fixed.width, 94)
            self.assertFalse(status["disconnect"])

    def test_surface_version_mismatch_keeps_native_interpolation_on_normal_delivery(self):
        from frelio.engine import FACTORY_RULES, CudaDevice
        from frelio.policy import Policy
        from potplayer import pipeline, telemetry

        lock = json.loads((FACTORY_RULES.parent / "dependencies.lock.json").read_text(encoding="utf8"))
        self.assertEqual(pipeline.SURFACE_ABI, lock["surfaceAbi"])
        doc = Policy(FACTORY_RULES).document
        doc["pipelines"] = [{"id": "watch", "nodes": [
            {"node": "upscale", "model": "performance"}, {"node": "rife", "factor": 2}]}]
        clip = vs.core.std.BlankClip(width=96, height=64, format=vs.YUV420P8, fpsnum=24, fpsden=1)
        runner = pipeline.Runner(doc, Path("."), {**DEFAULTS, "gpu_delivery": True}, packed=8)
        with (tempfile.TemporaryDirectory() as tmp, patch.object(pipeline, "STATE", Path(tmp)),
              patch.object(pipeline, "cuda_device", return_value=CudaDevice("test", (8, 9))),
              patch.object(pipeline, "backend_issue", return_value=""),
              patch.object(pipeline, "model_path", return_value=Path(__file__)),
              patch.object(runner, "native_plugin") as plugin):
            bridge = plugin.return_value
            scaled = clip.std.BlankClip(width=192, height=128)
            for version in (pipeline.SURFACE_ABI, 0, pipeline.SURFACE_ABI + 1, AttributeError()):
                with self.subTest(version=version):
                    bridge.reset_mock()
                    bridge.Native.side_effect = [scaled, scaled.std.AssumeFPS(fpsnum=48, fpsden=1)]
                    bridge.SurfaceVersion.side_effect = [version]
                    output, status = runner.build(clip, 60)
                    self.assertEqual(output.fps, 48)
                    stage = status["stages"][-1]
                    matching = version == pipeline.SURFACE_ABI
                    bridge.SurfaceVersion.assert_called_once()
                    self.assertEqual("share_output" in bridge.Native.call_args_list[0].kwargs, matching)
                    self.assertEqual("packed" in bridge.Native.call_args.kwargs, matching)
                    self.assertEqual("terminal_depth" in stage, matching)
                    if not matching:
                        self.assertIn("接口版本不匹配", telemetry._delivery_note(status, [stage]))

    def test_old_filter_missing_abi_never_requests_packed_output(self):
        import os
        import runpy
        from types import SimpleNamespace
        from unittest.mock import Mock
        from potplayer import pipeline, display

        # Keep a real .vpy entry point but replace its graph and status writer.
        for enabled in (True, False):
            stage = {"gpu_delivery": enabled}
            result = SimpleNamespace(set_output=Mock())
            fake = Mock(return_value=(result, {"stages": [stage], "source_radius": 1, "disconnect": False}))
            api = dict(vars(pipeline), run=fake)
            with (self.subTest(enabled=enabled), patch.dict(os.environ, FRELIO_PACKED="5"),
                  patch.object(display, "current_display", return_value=(60, "test")),
                  patch("frelio.engine.atomic_text"), tempfile.TemporaryDirectory() as tmp,
                  patch.object(runpy, "run_path", return_value={**api, "STATE": Path(tmp)})):
                path = Path(pipeline.__file__).with_name("frelio.vpy")
                env = {"__file__": str(path), "VpsFilterSource": object(), "VpsFilterPackedDepth": 8}
                exec(compile(path.read_text(encoding="utf8"), str(path), "exec"), env)
                self.assertEqual(fake.call_args.kwargs["packed"], 0)
                self.assertEqual(env["VpsFilterPackedOutput"], 0)
                self.assertEqual("delivery_issue" in stage, enabled)

    def test_native_preparation_failures_preserve_following_nodes(self):
        from frelio.engine import FACTORY_RULES, CudaDevice
        from frelio.policy import Policy
        from potplayer import pipeline

        doc = Policy(FACTORY_RULES).document
        doc["pipelines"] = [{"id": "watch", "nodes": [{"node": "rife"}, {"node": "crop", "left": 2}]}]
        src = vs.core.std.BlankClip(width=96, height=64, format=vs.YUV420P8, fpsnum=24, fpsden=1)
        runner = pipeline.Runner(doc, Path("."), DEFAULTS)
        with (tempfile.TemporaryDirectory() as tmp, patch.object(pipeline, "STATE", Path(tmp)),
              patch.object(pipeline, "cuda_device", return_value=CudaDevice("test", (8, 9))),
              patch.object(pipeline, "backend_issue", return_value=""),
              patch.object(pipeline, "model_path", return_value=Path(__file__)),
              patch.object(runner, "native_plugin", side_effect=vs.Error("missing bridge"))):
            for target, message in (("atomic_text", "read-only directory"), ("graph_model_dirs", "model copy failed"),
                                    (None, "missing bridge")):
                with self.subTest(target=target):
                    if target:
                        with patch.object(pipeline, target, side_effect=OSError(message)):
                            out, status = runner.build(src, 60)
                    else:
                        out, status = runner.build(src, 60)
                    self.assertEqual((out.width, out.fps), (94, src.fps))
                    self.assertIn(message, status["stages"][0]["error"])
                    self.assertEqual(status["stages"][1]["node"], "crop")

    def test_depth8_converts_only_ten_bit_and_preserves_timing_and_color(self):
        from potplayer import pipeline

        runner = pipeline.Runner({"pipelines": [{"id": "convert", "nodes": [{"node": "depth8"}, {"node": "depth8"}]}]},
                                 Path("."), DEFAULTS)
        for fmt in (vs.YUV420P8, vs.YUV420P10, vs.YUV422P10, vs.YUV444P10, vs.YUV420P16):
            source = vs.core.std.BlankClip(width=96, height=64, format=fmt, fpsnum=24000, fpsden=1001)
            if source.format.bits_per_sample == 10:
                props = dict(_Matrix=9, _Primaries=9, _Transfer=16, _Range=0, _AbsoluteTime=4.25, TestTag=12)
                if source.format.subsampling_w or source.format.subsampling_h:
                    props["_ChromaLocation"] = 0
                source = source.std.BlankClip(color=[65, 514, 513]).std.SetFrameProps(**props)
            out, status = runner.build(source, 60)
            if source.format.bits_per_sample != 10:
                self.assertIs(out, source)
                self.assertFalse(status["stages"])
                continue
            self.assertEqual([s["node"] for s in status["stages"]], ["depth8"])
            self.assertEqual((out.width, out.height, out.num_frames, out.fps), (96, 64, source.num_frames, source.fps))
            self.assertEqual(out.format.id, source.format.replace(bits_per_sample=8).id)
            with source.get_frame(0) as a, out.get_frame(0) as b, out.get_frame(1) as same:
                for prop in (*props, "_DurationNum", "_DurationDen"):
                    self.assertEqual(a.props[prop], b.props[prop])
                self.assertTrue({16, 17}.issuperset(bytes(b[0])))
                self.assertEqual(bytes(b[0]), bytes(same[0]))

    def test_probe_keeps_unmatched_depth_available_while_another_depth_has_a_rule(self):
        from potplayer import pipeline

        doc = {"pipelines": [{"id": "ten", "rules": [{"if": {"bit_depth": 10, "width_max": 1920}}],
                              "nodes": [{"node": "crop", "left": 2}]}]}
        runner = pipeline.Runner(doc, Path("."), DEFAULTS, probe=True)
        for fmt, w, profile, bypass, disconnect in (
            (vs.YUV420P16, 1920, "original", True, False), (vs.YUV420P8, 1920, "original", True, False),
            (vs.YUV420P10, 1920, "ten", False, False), (vs.YUV420P8, 3840, "original", True, True),
        ):
            with self.subTest(fmt=fmt, width=w):
                src = vs.core.std.BlankClip(width=w, height=1080, format=fmt)
                _, status = runner.build(src, 60)
                self.assertEqual((status["profile"], status["pass_through"], status["disconnect"]),
                                 (profile, bypass, disconnect))

    def test_noop_crop_and_resize_allow_directshow_to_disconnect(self):
        from potplayer import pipeline

        nodes = [{"node": "crop"}, {"node": "resize", "width": 1920, "height": 1080}]
        runner = pipeline.Runner({"pipelines": [{"id": "same", "nodes": nodes}]}, Path("."), DEFAULTS)
        source = vs.core.std.BlankClip(width=1920, height=1080, format=vs.YUV420P8)
        output, status = runner.build(source, 60, profile="same")
        self.assertIs(output, source)
        self.assertTrue(status["pass_through"])
        self.assertEqual(status["stages"], [])

    def test_resize_hits_exact_bound_before_chroma_alignment(self):
        from potplayer import pipeline

        source = vs.core.std.BlankClip(width=2148, height=1200, format=vs.YUV420P8)
        runner = pipeline.Runner({}, Path("."), DEFAULTS)
        output, _ = runner.resize(source, {"width": 1920, "height": 1080})
        self.assertEqual((output.width, output.height), (1920, 1072))

    def test_optional_nodes_and_crops_can_fail_independently(self):
        from potplayer import pipeline, telemetry

        nodes = [
            {"node": "vs", "filter": "missing_test_plugin.NotInstalled"},
            {"node": "shader", "file": "missing-test-shader.glsl"},
            {"node": "crop", "left": 162},
            {"node": "resize", "width": 80, "height": 48},
        ]
        document = {"pipelines": [{"id": "personal", "nodes": nodes}]}
        source = vs.core.std.BlankClip(width=160, height=96, format=vs.YUV420P8)
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            runner = pipeline.Runner(document, base, DEFAULTS)
            out, status = runner.build(source, 60, profile="personal")
            with out.get_frame(0) as frame:
                self.assertEqual((frame.width, frame.height), (80, 48))
            self.assertEqual([s["node"] for s in status["stages"]], ["vs", "shader", "crop", "resize"])
            self.assertTrue(all(s["preflight_blocked"] for s in status["stages"][:3]))
            self.assertIn("missing-test-shader.glsl", status["stages"][1]["error"])
            status_file = base / "status.json"
            status_file.write_text(json.dumps(status), encoding="utf-8")
            with (patch.object(telemetry, "STATUS_FILE", status_file),
                  patch.object(telemetry, "filter_status", return_value=(True, ""))):
                snapshot = telemetry.read_snapshot()
            self.assertFalse(snapshot["pass_through"])
            self.assertEqual(snapshot["backend_summary"], "部分节点未启用")
            self.assertIn("missing_test_plugin", snapshot["error"])
            nodes.pop()
            out, status = runner.build(source, 60, profile="personal")
            self.assertIs(out, source)
            self.assertTrue(status["pass_through"])
            self.assertTrue(all(s["preflight_blocked"] for s in status["stages"]))


@unittest.skipUnless(sys.platform == "win32", "Requires Windows filter registration API")
class PotPlayerStatusTest(unittest.TestCase):
    def test_renderer_present_without_private_interface(self):
        from potplayer import telemetry
        hint = telemetry._delivery_note({"downstream": "Frelio Video Renderer"}, [{"gpu_delivery": True}])
        self.assertIn("同一版本", hint)
        self.assertIn("D3D11", hint)

    def test_invalid_snapshot_does_not_interrupt_later_reads(self):
        from potplayer import telemetry

        info = {"width": 1920, "height": 1080, "fps": 24}
        good = {"profile": "original", "stages": [], "input": info, "output": info, "pass_through": True}
        with (tempfile.TemporaryDirectory() as temp, patch.object(telemetry, "filter_status", return_value=(True, ""))):
            path = Path(temp) / "status.json"
            with patch.object(telemetry, "STATUS_FILE", path):
                for raw in ([], {**good, "input": {**info, "fps": "24"}},
                            {**good, "stages": [{"node": "libaji", "models": [None]}]}):
                    with self.subTest(raw=raw):
                        path.write_text(json.dumps(raw), encoding="utf-8")
                        snapshot = telemetry.read_snapshot()
                        self.assertFalse(snapshot["available"])
                        self.assertIn("无法读取滤镜状态", snapshot["error"])
                path.write_text(json.dumps(good), encoding="utf-8")
                snapshot = telemetry.read_snapshot()
                self.assertTrue(snapshot["available"])
                self.assertEqual(snapshot["backend_summary"], "原画直通")
