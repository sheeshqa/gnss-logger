"""Evidence harness permits converter run dates, never science-data differences."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from stage47c_evidence import repeat_observation_proof


class RepeatEvidenceTests(unittest.TestCase):
    def test_only_converter_header_may_differ(self):
        with tempfile.TemporaryDirectory() as temporary:
            first, second = (Path(temporary) / name for name in ('a.obs', 'b.obs'))
            header = lambda text: text.ljust(60) + 'PGM / RUN BY / DATE\n'
            end = ''.ljust(60) + 'END OF HEADER\n'
            first.write_text(header('run one') + end + '> epoch\nG01 data\n', encoding='ascii')
            second.write_text(header('run two') + end + '> epoch\nG01 data\n', encoding='ascii')
            proof = repeat_observation_proof(first, second)
            self.assertTrue(proof['passed'])
            self.assertEqual(proof['differing_run_date_lines'], 1)
            for content in (header('run two') + end + '> shifted epoch\nG01 data\n',
                            header('run two') + end + '> epoch\nG01 changed\n',
                            header('run two') + end + '> epoch\n'):
                second.write_text(content, encoding='ascii')
                with self.assertRaises(ValueError):
                    repeat_observation_proof(first, second)
