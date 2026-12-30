from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from frelio import engine


class VsrHardwareTests(unittest.TestCase):
    def test_tensor_core_requirement_differs_from_frame_generation(self):
        for gpu, capability, vsr, vfg in (
            ("GeForce GTX 1080", (6, 1), False, False),
            ("GeForce GTX 1660 Ti", (7, 5), False, False),
            ("NVIDIA GeForce RTX 2060", (7, 5), True, False),
            ("NVIDIA GeForce RTX 3080", (8, 6), True, False),
            ("NVIDIA GeForce RTX 4090", (8, 9), True, True),
            ("NVIDIA GeForce RTX 5090", (12, 0), True, True),
        ):
            with self.subTest(gpu=gpu):
                device = engine.CudaDevice(gpu, capability)
                self.assertEqual(device.supports("vsr"), vsr)
                self.assertEqual(device.supports("vfg"), vfg)
                self.assertEqual(device.supports("vsr_streaming"), capability[0] >= 8)

    def test_each_effect_checks_its_own_dlls(self):
        device = engine.CudaDevice("GeForce RTX 4090", (8, 9))
        with TemporaryDirectory() as temp, patch.object(engine, "NVIDIA_VFG", Path(temp)):
            libs = Path(temp) / "libs"
            libs.mkdir()
            (Path(temp) / "frelio-vfg-color.fatbin").touch()
            for name in ("NVVideoEffects.dll", "NVCVImage.dll", "cudart64_12.dll", "nvngxruntime.dll",
                         "nvVFXVideoFrameGeneration.dll"):
                (libs / name).touch()
            self.assertEqual(engine.backend_issue("vfg", device), "")
            self.assertIn("缺少 NVIDIA VSR", engine.backend_issue("vsr", device))
            self.assertIn("缺少 NVIDIA VSR", engine.backend_issue("vsr_streaming", device))
            (libs / "nvVFXVideoSuperRes.dll").touch()
            (libs / "nvngx_vsr.dll").touch()
            self.assertEqual(engine.backend_issue("vsr", device), "")
            self.assertEqual(engine.backend_issue("vsr_streaming", device), "")
            (libs / "nvVFXVideoFrameGeneration.dll").unlink()
            self.assertEqual(engine.backend_issue("vsr", device), "")
