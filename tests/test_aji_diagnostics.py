"""Check libaji initialization errors in a process without previously loaded backends."""

from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from frelio import desktop_bridge
from frelio import engine
from frelio.engine import DATA, INFERENCE, RUNTIME, cuda_device
from potplayer import telemetry


class DriverTest(unittest.TestCase):
    def test_driver_api_check_only_blocks_known_incompatible_aji(self):
        gpu = engine.CudaDevice("RTX 3060 Ti", (8, 6))
        with TemporaryDirectory() as tmp, patch.object(engine, "INFERENCE", Path(tmp)):
            for name in engine.AJI_LIBRARIES:
                (Path(tmp) / name).touch()
            with patch.object(engine, "cuda_driver_api", return_value="12.8"), \
                    patch.object(engine, "vfx_runtime_available", return_value=True):
                self.assertIn("R580", engine.backend_issue("animejanai", gpu))
                self.assertFalse(engine.backend_issue("vsr", gpu))
                self.assertIn("RTX 40", engine.backend_issue("vfg", gpu))
            for api in ("13.0", ""):
                with patch.object(engine, "cuda_driver_api", return_value=api):
                    self.assertFalse(engine.backend_issue("animejanai", gpu))
            with patch.object(engine, "cuda_driver_api", return_value="13.5"):
                (Path(tmp) / "aji_trt.dll").touch()
                self.assertIn("混入", engine.backend_issue("animejanai", gpu))
                (Path(tmp) / "aji_cuda.dll").unlink()
                self.assertIn("缺少 aji_cuda.dll", engine.backend_issue("animejanai", gpu))

    def test_runtime_failure_does_not_confirm_target_fps(self):
        stage = {"node": "libaji", "models": [{"kind": "rife", "label": "RIFE", "kernel": "rife_v4.25"}]}
        source = {"width": 1920, "height": 1080, "fps": 24}
        raw = {"profile": "rife", "stages": [stage], "input": source, "output": {**source, "fps": 60}}
        for code, hint in ((126, "缺失"), (193, "损坏")):
            log = f"Native CUDA failed: Initializing libaji: aji_cuda.dll failed to load (error {code})"
            with patch.object(telemetry, "_native_log", return_value=log):
                status = telemetry._playback_status(raw, 1)
            self.assertIn(hint, status["error"])
            self.assertEqual(status["libaji_log"], log)
            self.assertEqual(status["output_state"], "unconfirmed")
            self.assertFalse(status["native_confirmed"])


@unittest.skipUnless(sys.platform == "win32", "Requires the Windows CUDA bridge")
class AjiDiagnosticsTest(unittest.TestCase):
    def test_desktop_rejects_malformed_image_without_loading_it(self):
        with TemporaryDirectory() as tmp, patch.object(desktop_bridge, "INFERENCE", Path(tmp)):
            (Path(tmp) / "aji.dll").write_bytes(b"not a DLL")
            self.assertIn("aji.dll 格式异常", desktop_bridge._aji_image_issue())

    def test_missing_or_invalid_backend_preserves_the_loader_error(self):
        python = RUNTIME / "vapoursynth" / "python.exe"
        bridge = DATA / "potplayer" / "frelio_libaji.dll"
        dispatcher = INFERENCE / "aji.dll"
        if not (python.is_file() and bridge.is_file() and dispatcher.is_file() and cuda_device()):
            self.skipTest("Requires portable VapourSynth, libaji and an NVIDIA CUDA device")

        probe = """
from pathlib import Path
import sys
import vapoursynth as vs
vs.core.std.LoadPlugin(sys.argv[1])
source = vs.core.std.BlankClip(width=192, height=128, length=6, format=vs.YUV420P8)
out = vs.core.frelio_aji.Native(source, library=str(Path("aji.dll").resolve()), config="test.conf",
                               models=".", rife=".", rife_code=425, ratio_num=2, stats="test.log")
try:
    out.get_frame(1)
except vs.Error as error:
    print(error)
"""
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            shutil.copyfile(dispatcher, folder / "aji.dll")
            (folder / "test.conf").write_text("[global]\nconfig_version=3\nbackend=CUDA\n", encoding="utf-8")
            for code in (126, 193):
                with self.subTest(code=code):
                    if code == 193:
                        (folder / "aji_cuda.dll").write_bytes(b"invalid DLL")
                    log = folder / "test.log"
                    log.unlink(missing_ok=True)
                    result = subprocess.run([python, "-X", "utf8", "-c", probe, bridge], cwd=folder, timeout=20,
                                            capture_output=True, encoding="utf-8", errors="replace")
                    self.assertEqual(result.returncode, 0, result.stderr)
                    detail = f"aji_cuda.dll failed to load (error {code})"
                    self.assertIn(detail, result.stdout)
                    text = log.read_text(encoding="utf-8")
                    self.assertTrue(text.startswith("Native CUDA failed: Initializing libaji:"), text)
                    self.assertIn(detail, text)
                    self.assertNotIn("aji_trt", text)
