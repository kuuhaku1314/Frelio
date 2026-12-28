"""Exercise the compiled filter with short local videos, without touching player settings."""

from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


@unittest.skipUnless(sys.platform == "win32", "DirectShow requires Windows")
class DirectShowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from potplayer import setup

        if not (setup.FILTER.is_file() and setup.BUNDLED_VSSCRIPT.is_file() and shutil.which("g++")):
            raise unittest.SkipTest("Requires the built AX, portable VapourSynth and MinGW")
        cls.folder = Path(cls.enterClassContext(TemporaryDirectory()))
        cls.graph = cls.folder / "graph.exe"
        cls.ax = Path(shutil.copyfile(setup.FILTER, cls.folder / setup.FILTER.name))
        cls.script = cls.folder / "test.vpy"
        cls.log = cls.folder / "filter.log"
        cls.clsid = setup.FILTER_CLSID
        (cls.folder / setup.FILTER_CONFIG.name).write_text(
            f"ScriptFile={cls.script}\nVSScriptPath={setup.BUNDLED_VSSCRIPT}\nRemoteControl=false\nLogFile={cls.log}\n",
            encoding="utf-8")
        subprocess.run(["g++", "-std=c++17", "-static", "-municode", Path(__file__).with_name("directshow_graph.cpp"),
                        "-o", cls.graph, "-lstrmiids", "-lole32", "-luuid"], check=True)

    def test_dolby_vision_side_data_does_not_survive_sample_reuse(self):
        result = subprocess.run([self.graph, self.ax, self.clsid, "--dovi-allocator"], cwd=self.folder,
                                capture_output=True, text=True, errors="replace", timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)

    def play(self, count, script, event=1, *, width=320):
        import winreg

        if not shutil.which("ffmpeg"):
            self.skipTest("Requires FFmpeg")
        for clsid in ("{B98D13E7-55DB-4385-A33D-09FD1BA26338}", "{EE30215D-164F-4A92-A4EB-9D4C13390F9F}"):
            try:
                winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"CLSID\{clsid}\InprocServer32").Close()
            except FileNotFoundError:
                self.skipTest("Requires 64-bit LAV Filters")
        video = self.folder / "test.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size={width}x180:rate=24",
                        "-frames:v", str(count), "-c:v", "libx264", "-bf", "0", video], check=True)
        self.script.write_text(script, encoding="utf-8")
        self.log.unlink(missing_ok=True)
        result = subprocess.run([self.graph, self.ax, self.clsid, video], cwd=self.folder,
                                capture_output=True, text=True, errors="replace", timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), f"event={event}")
        return self.log.read_text(encoding="utf-8", errors="replace")

    def test_non_aligned_width_survives_decoder_padding(self):
        # LAV can pad the input pitch to 1920. The visible width and the
        # rightmost luma/chroma samples must still match the source.
        width, count = 1908, 4
        dump = self.folder / "decoded.yuv"
        script = f"""import vapoursynth as vs
src = VpsFilterSource
assert src.width == {width} and src.height == 180
def capture(n, f):
    if n == 0:
        with open({str(dump)!r}, "wb") as out:
            for plane in range(3):
                out.write(bytes(f[plane]))
    return f
vs.core.std.ModifyFrame(src, clips=src, selector=capture).set_output()
"""
        log = self.play(count, script, width=width)
        self.assertEqual(log.count("Deliver output sample"), count)
        reference = subprocess.check_output(["ffmpeg", "-v", "error", "-i", self.folder / "test.mp4",
                                             "-frames:v", "1", "-pix_fmt", "yuv420p", "-f", "rawvideo", "-"])
        self.assertTrue(dump.read_bytes() == reference, "Decoded pixels differ at non-aligned width")

    def test_short_streams_deliver_every_frame_before_eos(self):
        for count in (1, 3, 24):
            with self.subTest(count=count):
                log = self.play(count, "VpsFilterSource.resize.Bicubic(width=160, height=90).set_output()")
                sent = re.findall(r"Deliver output sample\s+(\d+)", log)
                self.assertEqual(list(map(int, sent)), list(range(count)))
                stops = re.findall(r"stopTime\s+(\d+)", log)
                self.assertAlmostEqual(int(stops[-1]), count * 10_000_000 / 24, delta=1)

    def test_fractional_rate_keeps_the_last_partial_frame(self):
        # Exercise the same 2.5x scheduling as RIFE/VFG without requiring a CUDA card.
        script = """from vapoursynth import core
frames = core.std.Interleave([VpsFilterSource] * 5)[::2]
frames.std.AssumeFPS(fpsnum=60, fpsden=1).set_output()
"""
        for count, expected in ((3, 8), (24, 60)):
            with self.subTest(count=count):
                log = self.play(count, script)
                times = re.findall(r"startTime\s+(\d+) stopTime\s+(\d+)", log)
                self.assertEqual(log.count("Deliver output sample"), expected)
                self.assertEqual(len(times), expected)
                self.assertEqual([start for start, _ in times], ["0"] + [end for _, end in times[:-1]])
                self.assertAlmostEqual(int(times[-1][1]), count * 10_000_000 / 24, delta=1)

    def test_script_layout_change_aborts_before_copy(self):
        log = self.play(24, "src = VpsFilterSource\n"
                        "(src.resize.Bicubic(width=160, height=90) if VpsFilterIsProbe else src).set_output()",
                        event=3)  # EC_ERRORABORT
        self.assertIn("does not match the negotiated video format", log)
        self.assertNotIn("Deliver output sample", log)
