"""Interpolation rates and timing across the playback paths."""

from fractions import Fraction
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from frelio.animejanai import render_slots
from frelio.engine import DATA, FACTORY_RULES, RIFE, ROOT, backend_issue, model_path
from frelio.policy import DEFAULTS, Policy, Source, rife_ratio

try:
    import vapoursynth as vs
except ImportError:
    vs = None


class PlaybackRateTest(unittest.TestCase):
    def test_source_multiplier_and_fixed_60(self):
        ntsc = Fraction(24000, 1001)
        for rate, scaled in ((Fraction(24), Fraction(60)), (ntsc, Fraction(60000, 1001))):
            for kind in ("rife", "vfg"):
                with self.subTest(rate=rate, node=kind):
                    ratio = rife_ratio({"node": kind, "factor": 2.5}, float(rate), 60)
                    self.assertEqual(ratio, Fraction(5, 2))
                    self.assertEqual(rate * ratio, scaled)
                    self.assertEqual(rate * rife_ratio({"node": kind, "target_fps": 60}, float(rate), 60), 60)

    def test_fixed_factor_validation(self):
        policy = Policy(FACTORY_RULES)
        for kind in ("rife", "vfg"):
            node = {"node": kind}
            policy.pipelines[:] = [{"id": "cadence", "nodes": [node]}]
            for value in (2, 2.5, 4):
                node["factor"] = value
                policy.validate()
            for value in (True, 3, 2.55, "2.5"):
                node["factor"] = value
                with self.subTest(node=kind, factor=value), self.assertRaises(ValueError):
                    policy.validate()

    def test_mpv_rife_receives_fractional_multiplier(self):
        policy = Policy(FACTORY_RULES)
        policy.pipelines[:] = [{"id": "cadence", "nodes": [{"node": "rife", "factor": 2.5}]}]
        with patch("frelio.policy.model_path", return_value=Path(__file__)):
            plan = policy.resolve(Source(1920, 1080, 24000 / 1001, 60), "cadence", DEFAULTS)
        slot = render_slots({1: ("test", plan)})
        self.assertIn("chain_1_rife_factor_numerator=5\n", slot)
        self.assertIn("chain_1_rife_factor_denominator=2\n", slot)


class InterpolationTimingTest(unittest.TestCase):
    def test_fused_cut_and_tail_preserve_pixels_and_output_timestamps(self):
        dll = DATA / "potplayer" / "frelio_libaji.dll"
        policy = Policy(FACTORY_RULES)
        weight = policy.models["upscale"]["performance"]["file"]
        if (vs is None or not dll.is_file() or not model_path("upscale", weight).is_file()
                or not (RIFE / "rife_v4.25.onnx").is_file() or backend_issue("animejanai")):
            self.skipTest("Requires the native bridge and bundled RIFE and HD Performance weights")
        from potplayer import pipeline

        if not hasattr(vs.core, "frelio_aji"):
            vs.core.std.LoadPlugin(str(dll))
        source = vs.core.std.BlankClip(width=160, height=96, length=1, fpsnum=24, fpsden=1,
                                       format=vs.YUV420P8, color=[32, 128, 128])
        light = vs.core.std.BlankClip(source, color=[220, 128, 128])
        source = source + light + source + light

        def stamp(n, f):
            out = f.copy()
            out.props["_AbsoluteTime"] = n / 24
            return out

        source = source.std.ModifyFrame(source, stamp)
        motion = {"node": "rife", "factor": 2.5, "model": "rife425", "scene": 0.15}
        upscale = {"node": "upscale", "model": "performance"}
        doc = {**policy.document, "pipelines": [{"id": "fused", "nodes": [motion, upscale]},
                                                {"id": "spatial", "nodes": [upscale]}]}
        with tempfile.TemporaryDirectory() as temp, patch.object(pipeline, "STATE", Path(temp)):
            runner = pipeline.Runner(doc, ROOT, DEFAULTS)
            fused, _ = runner.build(source, 60, profile="fused")
            spatial, _ = runner.build(source, 60, profile="spatial")
            fused.std.SetVideoCache(mode=0)
            for n in (*range(10), 8, 1, 6, 8):
                with fused.get_frame(n) as actual, spatial.get_frame(n * 2 // 5) as reference:
                    self.assertEqual([bytes(p) for p in actual], [bytes(p) for p in reference])
                    self.assertAlmostEqual(actual.props["_AbsoluteTime"], n / 60, delta=1e-7)
                    self.assertAlmostEqual(actual.props["_DurationNum"] / actual.props["_DurationDen"],
                                           1 / 60, delta=1e-7)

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
            out, _ = pipeline.Runner(doc, ROOT, DEFAULTS).build(source, 60, profile="test")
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
