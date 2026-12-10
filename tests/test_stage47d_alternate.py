"""Alternate research launch staging without running any executable."""
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch, Mock
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import stage47d_alternate as alternate


class AlternateLaunchTests(unittest.TestCase):
    args = ['-r', 'ubx', '-v', '3.02', '-f', '4', '-o', 'output.obs',
            '-n', 'output.nav', 'input.ubx']

    def test_snapshot_exists_before_child_and_remains_unchanged(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            exe, clip = root/'fake.exe', root/'clip.ubx'
            exe.write_bytes(b'not executable'); clip.write_bytes(b'exact saved bytes')
            child = Mock(returncode=0)
            child.poll.return_value = child.wait.return_value = 0
            child.pid = 123
            def spawn(*args, **kwargs):
                self.assertEqual((kwargs['cwd']/'input.ubx').read_bytes(), clip.read_bytes())
                return child
            with patch.object(alternate, 'OUT', root), \
                    patch.object(alternate.subprocess, 'Popen', side_effect=spawn):
                result = alternate.launch(exe, alternate.e.fingerprint(exe),
                    self.args, root/'case', clip=clip)
            self.assertTrue(result['input_unchanged'])
            self.assertTrue(result['reaped'])
            self.assertEqual(clip.read_bytes(), b'exact saved bytes')

    def test_missing_clip_refuses_before_creating_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); exe = root/'fake.exe'; exe.write_bytes(b'not executable')
            with patch.object(alternate, 'OUT', root), patch.object(alternate.subprocess, 'Popen') as spawn:
                with self.assertRaises(ValueError):
                    alternate.launch(exe, alternate.e.fingerprint(exe), self.args, root/'case')
                spawn.assert_not_called()
            self.assertFalse((root/'case').exists())
