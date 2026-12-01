"""A skipped source frame must leave its elapsed time on the playback clock."""

from fractions import Fraction
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from engine import DATA, FACTORY_RULES, RIFE, backend_issue
from policy import DEFAULTS, Policy

try:
    import vapoursynth as vs
except ImportError:
    vs = None


class InterpolationTimingTest(unittest.TestCase):
    def test_fractional_interpolation_preserves_source_gaps_and_cuts(self):
        dll = DATA / "potplayer" / "frelio_libaji.dll"
        if vs is None or not dll.is_file() or not (RIFE / "rife_v4.25.onnx").is_file():
            self.skipTest("Requires the built VapourSynth bridge and bundled RIFE model")
        if issue := backend_issue("animejanai"):
            self.skipTest(issue)
        from potplayer import pipeline

        if not hasattr(vs.core, "frelio_aji"):
            vs.core.std.LoadPlugin(str(dll))
        ticks = 10_000_000
        durations = [416667, 416666, 416667, 2083333, 416667, 416666, 416667, 416667]
        timestamps = [3 * ticks]
        for duration in durations:
            timestamps.append(timestamps[-1] + duration)
        dark = vs.core.std.BlankClip(width=160, height=96, length=4, fpsnum=24, fpsden=1,
                                     format=vs.YUV420P8, color=[32, 128, 128])
        source = dark + vs.core.std.BlankClip(dark, color=[220, 128, 128])

        def stamp(n, f):
            frame = f.copy()
            frame.props["_AbsoluteTime"] = timestamps[n] / ticks
            frame.props["_DurationNum"] = durations[n]
            frame.props["_DurationDen"] = ticks
            return frame

        source = source.std.ModifyFrame(source, stamp)
        doc = Policy(FACTORY_RULES).document
        doc["pipelines"] = [{"id": "test", "nodes": [{"node": "rife", "target_fps": 60, "scene": 0.15}]}]
        with tempfile.TemporaryDirectory() as temp, patch.object(pipeline, "STATE", Path(temp)):
            out, _ = pipeline.Runner(doc, FACTORY_RULES.parent, DEFAULTS).build(source, 60, profile="test")
            self.assertEqual(out.num_frames, 20)
            elapsed = Fraction(0)
            for n in range(out.num_frames):
                index, phase = divmod(2 * n, 5)
                expected = timestamps[index] + Fraction(phase, 5) * durations[index]
                with out.get_frame(n) as frame:
                    self.assertLessEqual(abs(round(frame.props["_AbsoluteTime"] * ticks) - expected), 1)
                    self.assertLessEqual(abs(timestamps[0] + elapsed - expected), 1)
                    elapsed += Fraction(frame.props["_DurationNum"], frame.props["_DurationDen"]) * ticks
                    if index == 3:  # The cut must hold the dark frame across the gap.
                        self.assertEqual(frame[0][0, 0], 32)
            self.assertEqual(elapsed, sum(durations))
