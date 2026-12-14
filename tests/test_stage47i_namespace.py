"""Equivalent Win32 path spellings must not look like namespace escapes."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from gnss_logger.conversion.naming import _namespace_comparison, _namespace_guard


class NamespaceTests(unittest.TestCase):
    def test_comparison_normalizes_only_equivalent_windows_names(self):
        if os.name == 'nt':
            self.assertEqual(_namespace_comparison(Path('\\\\?\\C:\\owned\\data')),
                             Path('C:/owned/data'))
            self.assertEqual(_namespace_comparison(Path('\\\\?\\UNC\\server\\share\\data')),
                             Path('\\\\server\\share\\data'))
            device = Path('\\\\?\\GLOBALROOT\\Device\\HarddiskVolume1')
            self.assertEqual(_namespace_comparison(device), device)
        else:
            self.assertEqual(_namespace_comparison(Path('/owned/data')), Path('/owned/data'))

    def test_windows_extended_resolution_keeps_owned_namespace(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            parent = root/'external'/'2026'/'12'
            original = Path.resolve

            def alternate(path, *args, **kwargs):
                result = original(path, *args, **kwargs)
                if os.name == 'nt' and path == root/'external':
                    return Path('\\\\?\\'+str(result))
                return result

            with patch.object(Path, 'resolve', alternate):
                _namespace_guard(parent, root)
            self.assertFalse(parent.exists())

    def test_resolved_outside_namespace_is_still_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            original = Path.resolve

            def outside(path, *args, **kwargs):
                if path == root/'external':
                    return root.parent/'outside'
                return original(path, *args, **kwargs)

            with patch.object(Path, 'resolve', outside):
                with self.assertRaisesRegex(ValueError, 'alias or escapes'):
                    _namespace_guard(root/'external', root)
