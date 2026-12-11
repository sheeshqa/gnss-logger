"""Offline layout claims and publication fault/security tests."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from gnss_logger.recording.layout import SessionLayout, read_json, read_layout, _replace_json
from gnss_logger.session import file_fingerprint, write_new_json


class LayoutTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.owners = dict(run_id='1'*32, attempt_id='2'*32, journal_id='3'*32, connection_id='4'*32)
        self.directory = self.root/'internal'/self.owners['run_id']/'attempts'/self.owners['attempt_id']
        self.directory.mkdir(parents=True)
        self.layout = SessionLayout(self.root/'user', self.directory, 'gnss', self.owners)

    def freeze(self):
        self.layout.identify('ZED-X20P')
        self.layout.freeze('2026-12-01T08:01:46.987654+00:00')

    def primary(self):
        self.freeze()
        self.layout.primary_path.write_bytes(b'original primary')
        fingerprint = file_fingerprint(self.layout.primary_path)
        return dict(path=str(self.layout.primary_path), artifact_id=self.owners['journal_id'],
                    state='CLOSED_COMPLETE', kind='PRIMARY', **fingerprint)

    def test_namespace_and_fractional_reference(self):
        self.freeze()
        self.assertEqual(self.layout.base, 'GNSS_ZED-X20P_20261201_080146')
        self.assertEqual(self.layout.session_directory.parent, self.root/'user'/'GNSS'/'ZED-X20P'/'2026'/'12')
        self.assertEqual(read_layout(self.directory/'layout.json')['reference_utc'], '2026-12-01T08:01:46.987654+00:00')
        self.assertEqual(read_layout(self.directory/'layout.json'), read_layout(self.layout.session_directory/'session.json'))

    def test_authority_json_retries_only_known_windows_sharing_codes(self):
        target = self.root/'authority.json'
        target.write_text('{"owned": true}', encoding='utf-8')
        original = Path.read_text
        calls = []

        def transient(path, *args, **kwargs):
            if path == target and not calls:
                calls.append(path)
                error = PermissionError('sharing violation')
                error.winerror = 32
                raise error
            return original(path, *args, **kwargs)

        with patch.object(Path, 'read_text', transient):
            self.assertEqual(read_json(target), {'owned': True})
        self.assertEqual(len(calls), 1)

        denied = []

        def permanent(path, *args, **kwargs):
            if path == target:
                denied.append(path)
                raise PermissionError('not a Windows sharing code')
            return original(path, *args, **kwargs)

        with patch.object(Path, 'read_text', permanent):
            with self.assertRaises(PermissionError):
                read_json(target)
        self.assertEqual(len(denied), 1)

        attempts = []

        def persistently_locked(path, *args, **kwargs):
            if path == target:
                attempts.append(path)
                error = PermissionError('persistent Windows sharing violation')
                error.winerror = 32
                raise error
            return original(path, *args, **kwargs)

        with patch.object(Path, 'read_text', persistently_locked):
            with self.assertRaises(PermissionError):
                read_json(target)
        self.assertEqual(len(attempts), 11)

    def test_unknown_has_no_invented_epoch(self):
        self.layout.freeze()
        value = read_layout(self.directory/'layout.json')
        self.assertEqual(value['base'], 'GNSS_UNKNOWN_UNDATED')
        self.assertIsNone(value['model'])
        self.assertIsNone(value['reference_utc'])
        self.assertIn('undated', self.layout.session_directory.parts)

    def test_claim_survives_deleted_payload_and_aborted_reservation(self):
        self.freeze()
        handle, part, final, first = self.layout.reserve_segment(None)
        handle.close()
        part.unlink()
        handle, part, final, second = self.layout.reserve_segment('2026-12-02')
        handle.close()
        self.assertEqual((first, second), (1, 2))
        self.assertTrue(final.stem.endswith('_s002'))
        # A second attempt in the same run consumes the same sequence namespace.
        owners = dict(self.owners, attempt_id='5'*32)
        directory = self.directory.parent/owners['attempt_id']
        directory.mkdir()
        other = SessionLayout(self.root/'user', directory, 'gnss', owners)
        other.identify('ZED-X20P')
        other.freeze(self.layout.reference_utc)
        self.assertTrue(other.session_directory.name.endswith('_r002'))
        handle, _, _, third = other.reserve_segment(None)
        handle.close()
        self.assertEqual(third, 3)

    def test_primary_moves_once_and_recovery_is_idempotent(self):
        artifact = self.primary()
        original_inode = self.layout.primary_path.stat().st_ino
        self.layout.publish_primary(artifact)
        target = Path(artifact['path'])
        self.assertFalse(self.layout.primary_path.exists())
        self.assertEqual(target.stat().st_ino, original_inode)
        intent = self.directory/'primary-publication.json'
        self.assertEqual(SessionLayout.recover_primary(intent), target)
        self.assertFalse(SessionLayout.publication_status(intent)['descriptor_mapping_repair_required'])
        self.assertTrue(SessionLayout.publication_status(intent)['manifest_reconciliation_required'])

    def test_crash_after_move_requires_explicit_mapping_reconciliation(self):
        artifact = self.primary()
        with patch.object(self.layout, 'register', side_effect=OSError('crash after move')):
            with self.assertRaises(OSError):
                self.layout.publish_primary(artifact)
        intent = self.directory/'primary-publication.json'
        self.assertTrue(SessionLayout.recover_primary(intent).exists())
        self.assertTrue(SessionLayout.publication_status(intent)['descriptor_mapping_repair_required'])

    def test_forged_intent_cannot_move_unrelated_file(self):
        artifact = self.primary()
        with patch('gnss_logger.recording.layout.publish_exclusive', side_effect=OSError('interrupted')):
            with self.assertRaises(OSError):
                self.layout.publish_primary(artifact)
        intent = self.directory/'primary-publication.json'
        value = read_layout(intent)
        unrelated = self.root/'unrelated.ubx'
        unrelated.write_bytes(b'original primary')
        for field, malicious in (('source', str(unrelated)), ('target', str(self.root/'escaped.ubx')),
                                 ('run_id', '6'*32), ('sha256', '0'*64)):
            forged = dict(value, **{field: malicious})
            _replace_json(intent, forged)
            with self.subTest(field=field), self.assertRaises(ValueError):
                SessionLayout.recover_primary(intent)
            self.assertTrue(unrelated.exists())
            self.assertTrue(self.layout.primary_path.exists())

    def test_existing_destination_and_unverified_partial_preserve_primary(self):
        artifact = self.primary()
        destination = self.layout.session_directory/'ubx'/'primary'/(self.layout.base+'_primary_p001.ubx')
        destination.write_bytes(b'foreign')
        with self.assertRaises(FileExistsError):
            self.layout.publish_primary(artifact)
        self.assertEqual(destination.read_bytes(), b'foreign')
        self.assertTrue(self.layout.primary_path.exists())

    def test_unverified_partial_stays_in_staging(self):
        artifact = self.primary()
        artifact.update(state='UNVERIFIED', sha256=None)
        with self.assertRaises(ValueError):
            self.layout.publish_primary(artifact)
        self.assertEqual(self.layout.primary_path.read_bytes(), b'original primary')
        self.assertFalse(list((self.layout.session_directory/'ubx'/'primary').iterdir()))

    def test_hardlinked_source_is_rejected(self):
        import os
        artifact = self.primary()
        alias = self.root/'alias.ubx'
        os.link(self.layout.primary_path, alias)
        with self.assertRaises(ValueError):
            self.layout.publish_primary(artifact)
        self.assertEqual(alias.read_bytes(), b'original primary')
        self.assertTrue(self.layout.primary_path.exists())

    def test_preexisting_directory_aliases_rejected_before_writes(self):
        import os
        import subprocess
        for phase in ('staging', 'station', 'model', 'claims'):
            with self.subTest(phase=phase):
                base = self.root/phase
                target = base/'redirected'
                target.mkdir(parents=True)
                user = base/'user'
                directory = base/'internal'/self.owners['run_id']/'attempts'/self.owners['attempt_id']
                directory.mkdir(parents=True)
                links = dict(staging=user/'.staging', station=user/'GNSS',
                             model=user/'GNSS'/'ZED-X20P', claims=directory.parent.parent/'naming')
                link = links[phase]
                link.parent.mkdir(parents=True, exist_ok=True)
                if os.name == 'nt':
                    result = subprocess.run(['cmd', '/c', 'mklink', '/J', str(link), str(target)],
                                            capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.addCleanup(link.rmdir)
                else:
                    link.symlink_to(target, target_is_directory=True)
                    self.addCleanup(link.unlink)
                with self.assertRaisesRegex(ValueError, 'Aliased layout path'):
                    layout = SessionLayout(user, directory, 'gnss', self.owners)
                    layout.identify('ZED-X20P')
                    layout.freeze('2026-12-01T00:00:00Z')
                self.assertEqual(list(target.iterdir()), [])

    def test_windows_sharing_failure_retries_but_other_errors_propagate(self):
        target = self.directory/'test.json'
        error = PermissionError('sharing violation')
        error.winerror = 32
        with patch('gnss_logger.recording.layout.os.replace', side_effect=[error, None]) as mocked:
            _replace_json(target, {'value': 1})
            self.assertEqual(mocked.call_count, 2)
        with patch('gnss_logger.recording.layout.os.replace', side_effect=OSError('disk failure')):
            with self.assertRaises(OSError):
                _replace_json(target, {'value': 2})

