"""Opt-in data layout. UUID metadata is authoritative; names are presentation.

Claims are permanent, including abandoned sequence numbers. Payload publication
never copies bytes and recovery refuses ambiguous source/destination pairs.
"""
import json
import os
import re
import threading
import time
from pathlib import Path
import uuid

from ..capture.names import station_component
from ..session import file_fingerprint, write_new_json
from .contracts import identifier, utc
from .storage import publish_exclusive


_descriptor_lock = threading.RLock()


def _unaliased(path):
    """Check lexical ancestry BEFORE resolving or creating anything beneath it."""
    path = Path(path).absolute()
    for component in (path, *path.parents):
        if component.is_symlink() or (hasattr(component, 'is_junction') and component.is_junction()):
            raise ValueError('Aliased layout path: ' + str(component))
    return path


def _mkdir(path, **options):
    _unaliased(path)
    path.mkdir(**options)
    _unaliased(path)


def read_layout(path):
    """Cooperate with descriptor replacement on Windows (also for session.json)."""
    return read_json(path)


def read_json(path):
    """Read small authority metadata across atomic Windows publication windows."""
    with _descriptor_lock:
        path = Path(path)
        for attempt in range(11):
            try:
                text = path.read_text(encoding='utf-8-sig')
                break
            except OSError as error:
                if getattr(error, 'winerror', None) not in (5, 32, 33) or attempt == 10:
                    raise
                time.sleep(0.01 * (attempt + 1))
        return json.loads(text)


def _replace_json(path, value):
    with _descriptor_lock:
        _unaliased(path)
        temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
        write_new_json(temporary, value)
        # Other processes may briefly open a descriptor without FILE_SHARE_DELETE.
        # Retry only Windows sharing/access errors, never arbitrary I/O failures.
        for attempt in range(11):
            try:
                os.replace(temporary, path)
                return
            except OSError as error:
                if getattr(error, 'winerror', None) not in (5, 32, 33) or attempt == 10:
                    raise
                time.sleep(0.01 * (attempt + 1))


class SessionLayout:
    def __init__(self, user_root, directory, station, owners, expected_hz=1):
        self.root = _unaliased(user_root).resolve()
        self.directory = _unaliased(directory).resolve()
        self.station = station_component(station).upper()
        self.owners = dict(owners)
        for key in ('run_id', 'attempt_id', 'journal_id'):
            identifier(self.owners[key])
        self.model = self.reference_utc = self.session_directory = self.base = None
        self.artifacts = []
        from .time_policy import TimeResolver
        self.time = TimeResolver(expected_hz)
        self.naming_started_ns = None
        self.claims = self.directory.parent.parent / 'naming'
        _mkdir(self.claims, exist_ok=True)
        staging = self.root / '.staging' / owners['run_id'] / owners['attempt_id']
        _mkdir(staging, parents=True, exist_ok=False)
        self.primary_path = staging / (owners['journal_id'] + '.ubx.part')

    def prepare_primary(self):
        """Recheck immediately before the controller opens the primary writer."""
        return _unaliased(self.primary_path)

    @property
    def ready(self):
        return self.session_directory is not None

    def identify(self, model):
        if model not in ('ZED-F9P', 'ZED-X20P'):
            raise ValueError('Unsupported verified model')
        if self.ready and model != self.model:
            raise ValueError('Naming snapshot is immutable')
        self.model = model

    def observe(self, frames, monotonic_ns):
        if self.ready or self.model is None:
            return
        if self.naming_started_ns is None:
            self.naming_started_ns = monotonic_ns
        for frame in frames:
            candidate = self.time.candidate
            decision = self.time.update(frame, monotonic_ns)
            # Confirmed RAWX names the session even when the held cross-midnight
            # delivery range must conservatively remain undated.
            if candidate is not None and self.time.state == 'VALID' and decision['release']:
                self.freeze(candidate['utc'])
                return
        if monotonic_ns - self.naming_started_ns >= 30_000_000_000:
            self.freeze()  # Explicit bounded wait; never substitute host UTC.

    def freeze(self, reference_utc=None):
        if self.ready:
            return
        stamp = utc(reference_utc) if reference_utc else None
        self.reference_utc = reference_utc
        model = self.model or 'UNKNOWN'
        self.base = self.station + '_' + model + '_' + (stamp.strftime('%Y%m%d_%H%M%S') if stamp else 'UNDATED')
        parent = self.root / self.station / model
        parent = parent / stamp.strftime('%Y') / stamp.strftime('%m') if stamp else parent / 'undated'
        _mkdir(parent, parents=True, exist_ok=True)
        number = 1
        while True:
            candidate = parent / (self.base + ('' if number == 1 else f'_r{number:03d}'))
            try:
                _mkdir(candidate)
                break
            except FileExistsError:
                number += 1
        self.session_directory = candidate
        write_new_json(_unaliased(candidate / '.owner.json'), dict(self.owners))
        _mkdir(candidate / 'ubx' / 'primary', parents=True)
        _mkdir(candidate / 'ubx' / 'segments')
        self.save()

    def descriptor(self):
        return dict(schema_id='gnss_logger.data_layout', schema_version=1,
            run_id=self.owners['run_id'], attempt_id=self.owners['attempt_id'],
            user_root=str(self.root), metadata_directory=str(self.directory),
            session_directory=str(self.session_directory), base=self.base,
            station=self.station, model=self.model, reference_utc=self.reference_utc,
            time_source='RAWX' if self.reference_utc else 'NONE',
            time_confidence='two_consistent_rawx' if self.reference_utc else 'UNDATED',
            commit_state='PROVISIONAL', manifest_path=str(self.directory / 'manifest.json'),
            artifacts=self.artifacts)

    def save(self):
        value = self.descriptor()
        _replace_json(self.directory / 'layout.json', value)
        _replace_json(self.session_directory / 'session.json', value)

    def reserve_segment(self, day):
        if not self.ready:
            raise RuntimeError('Naming snapshot is not ready')
        number = 1
        while True:
            claim = self.claims / f's{number:03d}.json'
            try:
                write_new_json(_unaliased(claim), dict(self.owners, index=number))
                break
            except FileExistsError:
                number += 1
        stem = self.base + ('_' if day else '_undated_') + f's{number:03d}'
        final = self.session_directory / 'ubx' / 'segments' / (stem + '.ubx')
        part = final.with_name(final.name + '.part')
        if final.exists():
            raise FileExistsError(final)
        _unaliased(final)
        handle = _unaliased(part).open('xb', buffering=0)
        if final.exists():
            handle.close()
            raise FileExistsError(final)
        return handle, part, final, number

    def register(self, record, index):
        entry = dict(artifact_id=record['artifact_id'], path=record['path'],
            stem=Path(record['final_path'] if 'final_path' in record else record['path']).stem,
            role=record['kind'], index=index, source_ranges=[],
            bytes=record['bytes'], sha256=record['sha256'], state=record['state'])
        if record['kind'] != 'PRIMARY':
            entry['source_ranges'] = [dict(journal_id=self.owners['journal_id'],
                start=record['source_start'], end=record['source_end'],
                range_index=str(self.directory / 'projection-ranges.jsonl'),
                coverage='ENVELOPE_ONLY_USE_FRAME_RANGES_BY_ARTIFACT_ID')]
        self.artifacts.append(entry)
        self.save()

    def publish_primary(self, artifact):
        self.freeze()
        source = Path(artifact['path'])
        final = self.session_directory / 'ubx' / 'primary' / (self.base + '_primary_p001.ubx')
        if artifact['state'] != 'CLOSED_COMPLETE':
            final = final.with_name(final.name + '.part')
        intent = dict(schema_id='gnss_logger.data_layout.publication', schema_version=1,
            **self.owners, source=str(source), target=str(final),
            user_root=str(self.root), session_directory=str(self.session_directory),
            metadata_directory=str(self.directory),
            bytes=artifact['bytes'], sha256=artifact['sha256'])
        intent_path = self.directory / 'primary-publication.json'
        write_new_json(_unaliased(intent_path), intent)
        self.recover_primary(intent_path, _on_verified=lambda target: artifact.update(path=str(target)))
        self.register(dict(artifact, final_path=str(final).removesuffix('.part')), 1)

    @staticmethod
    def recover_primary(intent_path, _on_verified=None):
        """Finish a verified move; return its locator, NOT a manifest repair.

        After crash recovery callers must reconcile layout/terminal manifest.
        A committed move alone never means the recording manifest is committed.
        """
        intent_path = Path(intent_path)
        value = json.loads(intent_path.read_text(encoding='utf-8'))
        if value.get('schema_id') != 'gnss_logger.data_layout.publication' or value.get('schema_version') != 1:
            raise ValueError('Unknown publication intent')
        for key in ('run_id', 'attempt_id', 'journal_id', 'connection_id'):
            identifier(value[key])
        if type(value['bytes']) is not int or value['bytes'] < 0 or not isinstance(value['sha256'], str) or not re.fullmatch('[0-9a-f]{64}', value['sha256']):
            raise ValueError('Publication requires a verified fingerprint')
        def plain(path):
            path = Path(path)
            if not path.is_absolute():
                raise ValueError('Absolute publication locator required')
            for component in (path, *path.parents):
                if component.is_symlink() or (hasattr(component, 'is_junction') and component.is_junction()):
                    raise ValueError('Aliased publication path')
            if path != path.resolve():
                raise ValueError('Non-canonical publication path')
            if path.is_file() and path.stat().st_nlink != 1:
                raise ValueError('Hardlinked publication path')
            return path
        plain(intent_path.absolute())
        internal = plain(value['metadata_directory'])
        if internal != intent_path.resolve().parent or internal.name != value['attempt_id'] or internal.parent.name != 'attempts' or internal.parent.parent.name != value['run_id']:
            raise ValueError('Publication metadata ownership mismatch')
        root, session = plain(value['user_root']), plain(value['session_directory'])
        if root not in session.parents:
            raise ValueError('Session escapes user root')
        descriptor = json.loads(plain(internal / 'layout.json').read_text(encoding='utf-8'))
        for key in ('run_id', 'attempt_id', 'user_root', 'session_directory', 'metadata_directory'):
            if descriptor.get(key) != value[key]:
                raise ValueError('Publication disagrees with layout ownership')
        if descriptor.get('schema_id') != 'gnss_logger.data_layout' or descriptor.get('schema_version') != 1:
            raise ValueError('Unknown layout descriptor')
        claim = json.loads(plain(session / '.owner.json').read_text(encoding='utf-8'))
        if any(claim.get(key) != value[key] for key in ('run_id', 'attempt_id', 'journal_id', 'connection_id')):
            raise ValueError('Session owner claim mismatch')
        source, target = plain(value['source']), plain(value['target'])
        staging = root / '.staging' / value['run_id'] / value['attempt_id']
        if source.parent != staging or source.name not in (value['journal_id'] + '.ubx', value['journal_id'] + '.ubx.part'):
            raise ValueError('Primary source escapes owned staging')
        if target.parent != session / 'ubx' / 'primary' or target.name not in (descriptor['base'] + '_primary_p001.ubx', descriptor['base'] + '_primary_p001.ubx.part'):
            raise ValueError('Primary target escapes owned session')
        expected = dict(bytes=value['bytes'], sha256=value['sha256'])
        if source.exists() and target.exists():
            raise FileExistsError('Ambiguous primary publication; both paths exist')
        existing = source if source.exists() else target
        if file_fingerprint(existing) != expected:
            raise ValueError('Primary publication fingerprint mismatch')
        if existing == source:
            publish_exclusive(source, target)
        # Preserve the physical locator even if commit/descriptor publication fails.
        if _on_verified is not None:
            _on_verified(target)
        commit = intent_path.with_name('primary-publication.committed.json')
        if not commit.exists():
            write_new_json(commit, value)
        elif json.loads(commit.read_text(encoding='utf-8')) != value:
            raise ValueError('Publication commit disagrees with intent')
        return target

    @staticmethod
    def publication_status(intent_path):
        """Read-only crash diagnostic; mapping repair is an explicit next step."""
        value = json.loads(Path(intent_path).read_text(encoding='utf-8'))
        source, target = Path(value['source']), Path(value['target'])
        descriptor = json.loads((Path(intent_path).parent / 'layout.json').read_text(encoding='utf-8'))
        mapped = any(a['artifact_id'] == value['journal_id'] and a['path'] == str(target)
                     for a in descriptor['artifacts'])
        return dict(source_exists=source.exists(), target_exists=target.exists(),
                    descriptor_mapping_repair_required=not mapped,
                    manifest_reconciliation_required=True,
                    automatic_manifest_repair=False)
