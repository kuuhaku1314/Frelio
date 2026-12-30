import ctypes
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from frelio.animejanai import native_kernels, render_slots
from frelio.engine import DATA, FACTORY_RULES, RIFE, backend_issue, model_path
from frelio.policy import DEFAULTS, Policy
from frelio import config
from potplayer import telemetry

try:
    import vapoursynth as vs
except ImportError:
    vs = None


class DuplicateSettingsTest(unittest.TestCase):
    def test_existing_settings_default_on_and_saved_false_reaches_mpv(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            with patch.object(config, "SETTINGS_FILE", path):
                for text, expected in [('{}', True), ('{"reuse_duplicates": false}', False)]:
                    path.write_text(text, encoding="utf-8")
                    enabled = config.read_settings()["reuse_duplicates"]
                    self.assertIs(enabled, expected)
                    value = "yes" if enabled else "no"
                    self.assertIn(f"reuse_held_frames={value}\n", render_slots({}, reuse_held_frames=enabled))

    def test_gpu_labels_require_runtime_evidence(self):
        stream = {"width": 640, "height": 360, "fps": 24}
        stage = {"node": "libaji", "models": [{"kind": "vfg", "label": "VFG", "kernel": "nvidia_vfg"}], "terminal_depth": 10}
        status = {"profile": "vfg", "stages": [stage], "input": stream, "output": stream}
        for log, expected, pulse in [
            ("Renderer feedback 3", "pending", False),
            ("GPU terminal 72 CPU fallback 0 slots 8 pulse 0", "pending", False),
            ("GPU terminal 72 CPU fallback 0 slots 8\nRenderer input GPU 0 CPU 8", "cpu", False),
            ("GPU terminal 72 CPU fallback 1 slots 8\nRenderer input GPU 68 CPU 0", "mixed", False),
            ("GPU terminal 240 CPU fallback 0 slots 8 pulse 35\nRenderer input GPU 220 CPU 0", "gpu", True),
        ]:
            with patch.object(telemetry, "_native_log", return_value=log):
                snapshot = telemetry._playback_status(status, 1)
                self.assertEqual(snapshot["delivery"], expected)
                self.assertEqual("渲染反馈" in snapshot["stages"][0]["display_title"], pulse)

    def test_vfg_memory_fallback_is_visible_only_for_confirmed_single_instance(self):
        stream = {"width": 3840, "height": 2160, "fps": 120}
        stage = {"node": "libaji", "vfg_parallel": "auto", "terminal_depth": 8,
                 "models": [{"kind": "vfg", "label": "VFG", "kernel": "nvidia_vfg"}]}
        status = {"profile": "vfg", "stages": [stage], "input": stream, "output": stream}
        base = "Native kernels: nvidia_vfg (NVIDIA VFX SDK, High, RGBA8)\n"
        for reason, message in [("insufficient free memory", "显存余量不足"),
                                ("memory budget unavailable", "无法估算显存")]:
            for workers in (1, 2):
                log = base + f"Single VFG: {reason}\nVFG workers {workers} predicted 10 used 8 secondary 0"
                with patch.object(telemetry, "_native_log", return_value=log):
                    title = telemetry._playback_status(status, 1)["stages"][0]["display_title"]
                    self.assertEqual(message in title, workers == 1)

    def test_vfg_dual_label_requires_consumed_predictions(self):
        stream = {"width": 3840, "height": 2160, "fps": 60}
        stage = {"node": "libaji", "vfg_parallel": "dual", "terminal_depth": 8,
                 "models": [{"kind": "vfg", "label": "VFG", "kernel": "nvidia_vfg"}]}
        status = {"profile": "vfg", "stages": [stage], "input": stream, "output": stream}
        log = "Native kernels: nvidia_vfg (NVIDIA VFX SDK, High, RGBA8)\nDual VFG\n"
        for workers, used, label in [(2, 0, ""), (2, 1, "双实例"), (1, 1, "单实例"), (1, 0, "单实例")]:
            stats = f"VFG workers {workers} predicted 10 used 8 secondary {used}"
            with patch.object(telemetry, "_native_log", return_value=log + stats):
                title = telemetry._playback_status(status, 1)["stages"][0]["display_title"]
                self.assertEqual("双实例" in title, label == "双实例")
                self.assertEqual("单实例" in title, label == "单实例")

    def test_active_renderer_is_independent_of_registration_and_transport(self):
        from potplayer.setup import RENDERER_CLSID

        raw = {"renderer": "Frelio Video Renderer", "renderer_clsid": RENDERER_CLSID.lower(),
               "downstream": "DirectVobSub"}
        result = telemetry._renderer_info(raw, [{"gpu_delivery": True}])
        self.assertTrue(result["fvr_active"])
        self.assertEqual(result["delivery"], "cpu")
        self.assertFalse(telemetry._renderer_info(dict(raw, renderer_clsid="unknown"), [])["fvr_active"])
        self.assertFalse(telemetry._renderer_info({"renderer": "unknown"}, [])["renderer_name"])

    def test_subtitle_warning_needs_a_confirmed_downstream_blocker(self):
        stream = {"width": 640, "height": 360, "fps": 24}
        node = {"node": "libaji", "gpu_delivery": True, "models": []}
        raw = {"profile": "vfg", "input": stream, "output": stream, "stages": [node]}
        for name in ("", "MPC Video Renderer", "Enhanced Video Renderer", "unknown"):
            self.assertFalse(telemetry._playback_status(dict(raw, downstream=name), 1)["delivery_note"])
        raw["downstream"] = "DirectVobSub (auto-loading version)"
        self.assertIn("PGS", telemetry._playback_status(raw, 1)["delivery_note"])
        node["gpu_delivery"] = False
        self.assertFalse(telemetry._playback_status(raw, 1)["delivery_note"])
        node.update(terminal_depth=8, gpu_delivery=True)
        with patch.object(telemetry, "_native_log", return_value="GPU terminal 0 CPU fallback 1"):
            self.assertIn("CPU", telemetry._playback_status(raw, 1)["delivery_note"])
        self.assertFalse(telemetry._playback_status(raw, 1)["delivery_note"])

    def test_a_held_picture_does_not_confirm_vfg_until_it_interpolates(self):
        stream = {"width": 640, "height": 360, "fps": 24}
        stage = {"node": "libaji", "models": [{"kind": "vfg", "label": "NVIDIA VFG", "kernel": "nvidia_vfg"}]}
        status = {"profile": "vfg", "stages": [stage], "input": stream, "output": {**stream, "fps": 48}}
        held = "Exact duplicate: skipped interpolation"
        kernel = "Native kernels: nvidia_vfg (NVIDIA VFX SDK, High, RGBA8)"
        with patch.object(telemetry, "is_potplayer_alive", return_value=True):
            for log, expected, confirmed in [(held, "reused", False), (held + "\n" + kernel, "cuda-native", True)]:
                with patch.object(telemetry, "_native_log", return_value=log):
                    snapshot = telemetry._playback_status(status, 1)
                self.assertEqual(snapshot["stages"][0]["state"], expected)
                self.assertIs(snapshot["native_confirmed"], confirmed)

    def test_upscale_status_uses_observed_reuse_counts(self):
        stream = {"width": 640, "height": 360, "fps": 24}
        stage = {"node": "libaji", "models": [{"kind": "upscale", "label": "HD 2×", "kernel": "hd"}]}
        status = {"profile": "up", "stages": [stage], "input": stream, "output": stream}
        log = "1. Applied Model: hd; New Video Resolution: 1280x720\n   native kernels: SPAN\nHeld frames: reused 72 of 256"
        with patch.object(telemetry, "_native_log", return_value=log), patch.object(telemetry, "is_potplayer_alive", return_value=True):
            snapshot = telemetry._playback_status(status, 1)
        self.assertTrue(snapshot["native_confirmed"])
        self.assertIn("静帧复用 28%", snapshot["stages"][0]["display_title"])

    def test_custom_model_names_and_repeated_nodes_are_confirmed_separately(self):
        stream = {"width": 640, "height": 360, "fps": 24}
        model = {"kind": "restore", "label": "修复", "kernel": "My Fix (v1)"}
        stage = {"node": "libaji", "models": [model, model]}
        raw = {"profile": "custom", "stages": [stage], "input": stream, "output": stream}
        entry = "1. Applied Model: My Fix (v1); New Video Resolution: 640x360\n   native kernels: SPAN\n"
        self.assertEqual(native_kernels(entry + "2. Applied Temporal Model: My Fix (7 frames); New Video Resolution: 640x360\r\n"
                                       "   native kernels: TemporalFix\r\n3. Applied Model: partial; New Video Resolution: 640x360"),
                         {"My Fix (v1)": 1, "My Fix": 1})
        for count in (1, 2):
            with patch.object(telemetry, "_native_log", return_value=entry * count):
                snapshot = telemetry._playback_status(raw, 1)
                self.assertEqual(snapshot["native_confirmed"], count == 2)

    def test_rife_requires_its_own_native_detail(self):
        log = ("1. Applied RIFE v4221 Interpolation 2.500x; New Video FPS: 60.000\n   native kernels: 4 blocks\n"
               "2. Padded to 1920x1088, applied RIFE v425 Interpolation 2.500x, cropped back to 1920x1080\n"
               "   native kernels: 5 blocks\n3. Applied RIFE v425 Interpolation 2.000x\n   (native kernels not used: example)")
        self.assertEqual(native_kernels(log), {"rife_v4.22_lite": 1, "rife_v4.25": 1})


@unittest.skipUnless(vs is not None, "Requires VapourSynth")
class DuplicateFrameTest(unittest.TestCase):
    def test_exact_pairs_share_pixels_but_keep_current_properties_and_timing(self):
        from potplayer import pipeline

        doc = Policy(FACTORY_RULES).document
        dll = DATA / "potplayer" / "frelio_libaji.dll"
        weight = doc["models"]["restore"]["deh264"]["file"]
        if (not dll.is_file() or not model_path("restore", weight).is_file()
                or not (RIFE / "rife_v4.25.onnx").is_file() or backend_issue("animejanai")):
            self.skipTest("Requires the native bridge and bundled RIFE and DeH264 weights")
        if not hasattr(vs.core, "frelio_aji"):
            vs.core.std.LoadPlugin(str(dll))
        doc["pipelines"] = [
            {"id": "interpolate", "nodes": [{"node": "rife", "factor": 2}]},
            {"id": "spatial", "nodes": [{"node": "restore", "model": "deh264"}]},
        ]
        # Separate buffers, even width with padded strides, one changed sample at the end of each plane.
        for fmt in (vs.YUV420P8, vs.YUV420P10):
            blank = vs.core.std.BlankClip(width=318, height=180, format=fmt, length=7, fpsnum=24, fpsden=1)
            frames = []
            for n in range(7):
                frame = blank.get_frame(0).copy()
                for p in range(3):
                    samples = frame[p]
                    samples[-1, -1] = int((p == 1 and n >= 2) or (p == 2 and n >= 3) or (p == 0 and n == 4))
                frame.props.update({"_AbsoluteTime": n / 24, "_Transfer": 13 if n >= 5 else 1})
                if n % 2:
                    frame.props["CurrentSource"] = n
                frames.append(frame)
            source = blank.std.ModifyFrame(blank, lambda n, f: frames[n])

            def y_address(f):
                return ctypes.cast(f.get_read_ptr(0), ctypes.c_void_p).value

            with tempfile.TemporaryDirectory() as temp, patch.object(pipeline, "STATE", Path(temp)):
                for reuse in (True, False):
                    runner = pipeline.Runner(doc, Path("."), {**DEFAULTS, "reuse_duplicates": reuse})
                    out, _ = runner.build(source, 60, profile="interpolate")
                    for n in range(6):
                        with out.get_frame(2 * n + 1) as f:
                            # At n=4 both luma and transfer change. Never blend across the boundary.
                            self.assertEqual(y_address(f) == y_address(frames[n]), n == 4 or (reuse and n in (0, 5)))
                            self.assertAlmostEqual(f.props["_AbsoluteTime"], (2 * n + 1) / 48, delta=1e-7)

                    out, _ = runner.build(source, 60, profile="spatial")
                    out.std.SetVideoCache(mode=0)
                    outputs = [out.get_frame(n) for n in range(7)]
                    try:
                        for n, frame in enumerate(outputs):
                            self.assertEqual(frame.props.get("CurrentSource"), frames[n].props.get("CurrentSource"))
                            self.assertEqual(frame.props["_AbsoluteTime"], n / 24)
                            if n:
                                self.assertEqual(y_address(frame) == y_address(outputs[n - 1]), reuse and n in (1, 6))
                    finally:
                        for frame in outputs:
                            frame.close()

    def test_standalone_upscale_reuses_near_holds_and_resets_on_seek_and_color_changes(self):
        from potplayer import pipeline

        doc = Policy(FACTORY_RULES).document
        dll = DATA / "potplayer" / "frelio_libaji.dll"
        weight = doc["models"]["upscale"]["performance"]["file"]
        if not dll.is_file() or not model_path("upscale", weight).is_file() or backend_issue("animejanai"):
            self.skipTest("Requires the native bridge and HD Performance weights")
        if not hasattr(vs.core, "frelio_aji"):
            vs.core.std.LoadPlugin(str(dll))
        doc["pipelines"] = [{"id": "spatial", "nodes": [{"node": "upscale", "model": "performance"}]}]
        for fmt, unit in [(vs.YUV420P8, 1), (vs.YUV420P10, 4)]:
            base = vs.core.std.BlankClip(width=320, height=192, format=fmt, length=20, fpsnum=24, fpsden=1)

            def make(n, f):
                frame = f.copy()
                if 2 <= n < 8:  # Small isolated change fits the native tile threshold.
                    frame[0][80, 96] = 120 * unit
                if 8 <= n < 14:  # A changed 8x8 block is large enough to veto reuse.
                    for y in range(80, 88):
                        for x in range(96, 104):
                            frame[0][y, x] = 160 * unit
                frame.props.update({"_AbsoluteTime": n / 24, "_Transfer": 1 if n < 15 else 13, "Tag": n})
                return frame

            src = base.std.ModifyFrame(base, make)
            with tempfile.TemporaryDirectory() as tmp, patch.object(pipeline, "STATE", Path(tmp)):
                for reuse in (False, True):
                    runner = pipeline.Runner(doc, Path("."), {**DEFAULTS, "reuse_duplicates": reuse})
                    out, info = runner.build(src, 60, profile="spatial")
                    self.assertEqual(info["source_radius"], 2 if reuse else 0)
                    out.std.SetVideoCache(mode=0)
                    frames = [out.get_frame(n) for n in range(20)]
                    try:
                        addr = [ctypes.cast(f.get_read_ptr(0), ctypes.c_void_p).value for f in frames]
                        self.assertEqual(addr[2] == addr[0], reuse)
                        self.assertNotEqual(addr[8], addr[7])
                        self.assertNotEqual(addr[15], addr[14])
                        for n, f in enumerate(frames):
                            self.assertEqual((f.props["Tag"], f.props["_AbsoluteTime"]), (n, n / 24))
                        with out.get_frame(2) as sought:
                            if reuse:
                                self.assertNotEqual(bytes(sought[0]), bytes(frames[2][0]))
                            else:
                                self.assertEqual(bytes(sought[0]), bytes(frames[2][0]))
                        log = (Path(tmp) / "logs" / info["stages"][0]["log"]).read_text(encoding="utf-8")
                        self.assertEqual("Held-frame detection: libaji" in log, reuse)
                    finally:
                        for f in frames:
                            f.close()
