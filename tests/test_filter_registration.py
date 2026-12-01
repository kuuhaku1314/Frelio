from pathlib import Path
from subprocess import list2cmdline
import sys
import tempfile
import unittest
from unittest.mock import patch


@unittest.skipUnless(sys.platform == "win32", "Windows registry")
class FilterRegistrationTest(unittest.TestCase):
    def test_stale_paths_are_reported_and_repaired_in_the_global_ini_section(self):
        from potplayer import setup

        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            for key in ("FILTER", "LIBAJI_DLL", "FILTER_SCRIPT", "BUNDLED_VSSCRIPT", "FILTER_CONFIG"):
                local = base / getattr(setup, key).name
                local.touch()
                self.enterContext(patch.object(setup, key, local))
            self.enterContext(patch.object(setup, "_registered_filter", return_value=setup.FILTER))
            setup.FILTER_CONFIG.write_text("scriptFILE = D:/old/frelio.vpy\nLogFile=player.log\n[user]\ncolor=1\n")
            self.assertFalse(setup.filter_status()[0])
            setup.prepare_filter()
            self.assertTrue(setup.filter_status()[0])
            ini = setup.FILTER_CONFIG.read_text(encoding="utf-8")
            self.assertNotIn("D:/old", ini)
            self.assertIn("LogFile=player.log\n[user]\ncolor=1", ini)

    def test_another_installation_cannot_unregister_the_active_filter(self):
        from potplayer import setup

        with tempfile.TemporaryDirectory() as folder:
            other = Path(folder) / setup.FILTER.name
            other.touch()
            with (patch.object(setup, "_registered_filter", return_value=other),
                  patch.object(setup.win, "WinDLL") as load):
                with self.assertRaisesRegex(OSError, "对应的 Frelio 目录"):
                    setup.change_system_filter_registration(None, unregister=True)
                load.assert_not_called()

    def test_register_replaces_an_existing_or_orphaned_path_in_one_call(self):
        from potplayer import setup

        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            local = base / "current copy" / setup.FILTER.name
            local.parent.mkdir()
            local.touch()
            other = base / setup.FILTER.name
            other.touch()
            self.enterContext(patch.object(setup, "FILTER", local))
            self.enterContext(patch.object(setup, "LIBAJI_DLL", local))
            self.enterContext(patch.object(setup, "_registered_filter", return_value=other))
            prepare = self.enterContext(patch.object(setup, "prepare_filter"))
            shell = self.enterContext(patch.object(setup.win, "WinDLL")).return_value
            shell.ShellExecuteW.return_value = 42
            for existing, status in ((True, "另一份"), (False, "已移除")):
                if not existing:
                    other.unlink()
                self.assertIn(status, setup.filter_status()[1])
                shell.ShellExecuteW.reset_mock()
                self.assertTrue(setup.change_system_filter_registration(None))
                shell.ShellExecuteW.assert_called_once()
                self.assertEqual(shell.ShellExecuteW.call_args.args[3], list2cmdline([str(local)]))
            self.assertEqual(prepare.call_count, 2)
            self.assertTrue(setup.change_system_filter_registration(None, unregister=True))
            self.assertEqual(shell.ShellExecuteW.call_args.args[3], list2cmdline(["/u", str(local)]))
