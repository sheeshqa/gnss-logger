"""Small synthetic tests of evidence extraction, never the saved observations."""
import json
from pathlib import Path
import tempfile
import unittest

from tools.stage47a_evidence import excerpt, fingerprint
from gnss_logger.mock import synthetic_nav


class EvidenceExtractionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / 'primary.ubx'
        self.payload = synthetic_nav()
        self.source.write_bytes(b'prefix' + self.payload + b'suffix')
        self.before = fingerprint(self.source)
        self.receipts = self.root / 'receipts.jsonl'
        self.start, self.end = 6, 6 + len(self.payload)
        self.receipts.write_text('\n'.join(json.dumps(row) for row in (
            dict(start=0, end=9, sequence=0, monotonic_ns=1, received_utc='2026-12-03T00:00:00Z'),
            dict(start=9, end=self.source.stat().st_size, sequence=1, monotonic_ns=2,
                 received_utc='2026-12-03T00:00:01Z'))) + '\n', encoding='utf-8')

    def test_exact_bytes_and_original_receipt_boundaries(self):
        result = excerpt(self.source, self.receipts, self.root, 'sample', self.start, self.end)
        self.assertEqual(Path(result['path']).read_bytes(), self.payload)
        self.assertEqual(fingerprint(self.source), self.before)
        schedule = json.loads(Path(result['receipts']).read_text(encoding='utf-8'))
        self.assertEqual(schedule[0]['start'], 0)
        self.assertEqual(schedule[0]['original_start'], 0)
        self.assertEqual(schedule[-1]['end'], len(self.payload))
        self.assertEqual(schedule[-1]['original_end'], self.source.stat().st_size)
        self.assertEqual(result['messages'], {'02-13': 1})

    def test_exclusive_destination_and_budget(self):
        destination = self.root / 'occupied.ubx'
        destination.write_bytes(b'previous')
        with self.assertRaises(FileExistsError):
            excerpt(self.source, self.receipts, self.root, 'occupied', self.start, self.end)
        self.assertEqual(destination.read_bytes(), b'previous')
        with self.assertRaises(ValueError):
            excerpt(self.source, self.receipts, self.root, 'large', 0, 3 * 1024 * 1024)
        self.assertFalse((self.root / 'large.ubx').exists())
        self.assertEqual(fingerprint(self.source), self.before)

    def test_bad_checksum_is_not_a_valid_fixture(self):
        changed = bytearray(self.source.read_bytes())
        changed[self.end - 1] ^= 1
        self.source.write_bytes(changed)
        with self.assertRaisesRegex(ValueError, 'checksum'):
            excerpt(self.source, self.receipts, self.root, 'bad', self.start, self.end)
        self.assertFalse((self.root / 'bad.provenance.json').exists())
