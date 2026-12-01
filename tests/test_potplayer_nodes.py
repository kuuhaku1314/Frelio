"""A local node that cannot run should leave a usable clip for the next node."""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from policy import DEFAULTS

try:
    import vapoursynth as vs
except ImportError:
    vs = None


@unittest.skipUnless(vs is not None and sys.platform == "win32", "Requires VapourSynth on Windows")
class PotPlayerNodeTest(unittest.TestCase):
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
