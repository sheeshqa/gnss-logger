"""Fsynced JSONL auto accounting, schema v1; streaming scans keep IDs off RAM.

Each event has schema_version, run_id, attempt_id, artifact (the immutable
path/ID/bytes/sha256/utc_day identity), state and outcome. Optional epoch_evidence
extends schema v1 without relaxing its required fields. Latest event
wins. accepted/processing are recoverable after a crash; disabled requires an
explicit resume too. No converter output paths or commands are deserialized.
"""
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
from copy import deepcopy

from .epoch_accounting import validate as validate_epochs, empty_stats, account

from ..recording.layout import _unaliased
from ..recording.schema import validate_record
from ..session import file_fingerprint


class AutoLedger:
    STATES = {'accepted', 'processing', 'completed', 'deferred', 'disabled'}
    KEYS = ('path', 'run_id', 'attempt_id', 'artifact_id', 'bytes', 'sha256', 'utc_day')

    def __init__(self, path):
        self.path = _unaliased(path)
        self.directory = self.path.parent
        self.run_id = self.directory.parent.parent.name
        self.attempt_id = self.directory.name
        self._counts = dict.fromkeys(sorted(self.STATES), 0)
        self._stats = empty_stats()
        if (self.path.name != 'auto-ledger.jsonl' or not self.directory.is_dir()
                or self.directory.parent.name != 'attempts'
                or any(re.fullmatch('[a-f0-9]{32}', v) is None
                       for v in (self.run_id, self.attempt_id))):
            raise ValueError('Ledger requires an existing UUID run/attempt directory')
        lock_path = _unaliased(self.path.with_suffix(self.path.suffix+'.lock'))
        self._lock_file = lock_path.open('a+b')
        try:
            self._lock_file.seek(0)
            if os.name == 'nt':
                import msvcrt
                if lock_path.stat().st_size == 0:
                    self._lock_file.write(b'0')
                    self._lock_file.flush()
                self._lock_file.seek(0)
                msvcrt.locking(self._lock_file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if self.path.exists():
                for row in self.current():
                    self._counts[row['state']] += 1
                    account(self._stats, row, 1)
            else:
                with self.path.open('x', encoding='utf-8') as stream:
                    stream.flush()
                    os.fsync(stream.fileno())
        except BaseException:
            self._lock_file.close()
            raise

    def close(self):
        if not self._lock_file.closed:
            if os.name == 'nt':
                import msvcrt
                self._lock_file.seek(0)
                msvcrt.locking(self._lock_file.fileno(), msvcrt.LK_UNLCK, 1)
            self._lock_file.close()

    def events(self, end=None):
        _unaliased(self.path)
        with self.path.open(encoding='utf-8') as stream:
            while True:
                if end is not None and stream.tell() >= end:
                    return
                line = stream.readline(16385)
                if not line:
                    return
                if len(line) > 16384 or not line.endswith('\n'):
                    raise ValueError('Malformed or truncated auto ledger')
                row = json.loads(line)
                if (not isinstance(row, dict)
                        or set(row) not in ({'schema_version', 'run_id', 'attempt_id', 'artifact', 'state', 'outcome'},
                            {'schema_version', 'run_id', 'attempt_id', 'artifact', 'state', 'outcome', 'epoch_evidence'})
                        or type(row['schema_version']) is not int or row['schema_version'] != 1
                        or row['run_id'] != self.run_id or row['attempt_id'] != self.attempt_id
                        or not isinstance(row['state'], str) or row['state'] not in self.STATES
                        or (row['outcome'] is not None and not isinstance(row['outcome'], str))):
                    raise ValueError('Invalid auto ledger event')
                self.identity(row['artifact'])
                if 'epoch_evidence' in row:
                    validate_epochs(row['epoch_evidence'])
                yield row

    def identity(self, artifact):
        if (not isinstance(artifact, dict) or set(artifact) != set(self.KEYS)
                or artifact['run_id'] != self.run_id or artifact['attempt_id'] != self.attempt_id
                or not isinstance(artifact['artifact_id'], str)
                or re.fullmatch('[a-f0-9]{32}', artifact['artifact_id']) is None
                or type(artifact['bytes']) is not int or artifact['bytes'] < 0
                or not isinstance(artifact['sha256'], str)
                or re.fullmatch('[a-f0-9]{64}', artifact['sha256']) is None
                or (artifact['utc_day'] is not None and not isinstance(artifact['utc_day'], str))
                or not isinstance(artifact['path'], str) or not Path(artifact['path']).is_absolute()):
            raise ValueError('Invalid auto artifact identity')
        _unaliased(artifact['path'])

    def verify(self, artifact, *, check_content=True):
        self.identity(artifact)
        metadata = _unaliased(self.directory/'artifacts'/(artifact['artifact_id']+'.json'))
        authoritative = validate_record(json.loads(metadata.read_text(encoding='utf-8-sig')))
        if (authoritative['state'] != 'CLOSED_COMPLETE'
                or any(authoritative.get(k) != artifact[k] for k in self.KEYS)):
            raise ValueError('Auto artifact differs from closed authoritative metadata')
        # A terminal manifest must own the projection journal when present.
        manifest_path = self.directory/'manifest.json'
        if manifest_path.exists():
            manifest = validate_record(json.loads(_unaliased(manifest_path).read_text(encoding='utf-8-sig')))
            if (manifest['run_id'] != self.run_id or manifest['attempt_id'] != self.attempt_id
                    or not any(a['artifact_id'] == authoritative.get('journal_id')
                               and a['connection_id'] == authoritative.get('connection_id')
                               and a['kind'] == 'PRIMARY' for a in manifest['artifacts'])):
                raise ValueError('Auto artifact journal is not owned by terminal manifest')
        path = Path(artifact['path'])
        if (path.suffix.lower() != '.ubx' or not path.is_file() or path.stat().st_nlink != 1
                or path.stat().st_size != artifact['bytes']
                or (check_content and file_fingerprint(path) != dict(bytes=artifact['bytes'], sha256=artifact['sha256']))):
            raise ValueError('Auto source fingerprint or regular file identity changed')

    def latest(self, identifier):
        result = None
        for row in self.events():
            if row['artifact']['artifact_id'] == identifier:
                if result is not None and result['artifact'] != row['artifact']:
                    raise ValueError('Conflicting auto artifact identity')
                result = row
        return result

    def current(self, end=None):
        # Disposable disk index: JSONL remains authoritative. Never cache all IDs.
        with tempfile.TemporaryDirectory(prefix='gnss-auto-index-') as directory:
            connection = sqlite3.connect(str(Path(directory)/'index.sqlite3'))
            try:
                connection.execute('PRAGMA cache_size=-64')
                connection.execute('PRAGMA temp_store=FILE')
                connection.execute('CREATE TABLE entries (id TEXT PRIMARY KEY, identity TEXT, row TEXT, ordinal INTEGER)')
                for index, row in enumerate(self.events(end)):
                    identifier = row['artifact']['artifact_id']
                    identity = json.dumps(row['artifact'], sort_keys=True)
                    prior = connection.execute('SELECT identity FROM entries WHERE id=?', (identifier,)).fetchone()
                    if prior is not None and prior[0] != identity:
                        raise ValueError('Conflicting auto artifact identity')
                    connection.execute('INSERT OR REPLACE INTO entries VALUES (?,?,?,?)',
                                       (identifier, identity, json.dumps(row), index))
                for (raw,) in connection.execute('SELECT row FROM entries ORDER BY ordinal'):
                    yield json.loads(raw)
            finally:
                connection.close()

    def append(self, artifact, state, outcome=None, *, epoch_evidence=None):
        self.identity(artifact)
        previous = self.latest(artifact['artifact_id'])
        if previous is not None and previous['artifact'] != artifact:
            raise ValueError('Conflicting auto artifact identity')
        row = dict(schema_version=1, run_id=self.run_id, attempt_id=self.attempt_id,
                   artifact=artifact, state=state, outcome=outcome)
        if epoch_evidence is not None:
            row['epoch_evidence'] = dict(validate_epochs(epoch_evidence))
        elif previous is not None and 'epoch_evidence' in previous:
            row['epoch_evidence'] = previous['epoch_evidence']
        if outcome is not None and not isinstance(outcome, str):
            raise ValueError('Invalid ledger outcome')
        if state not in self.STATES:
            raise ValueError('Invalid ledger state')
        _unaliased(self.path)
        with self.path.open('a', encoding='utf-8', newline='\n') as stream:
            stream.write(json.dumps(row, separators=(',', ':'))+'\n')
            stream.flush()
            os.fsync(stream.fileno())
        if previous is not None:
            self._counts[previous['state']] -= 1
            account(self._stats, previous, -1)
        self._counts[state] += 1
        account(self._stats, row, 1)

    def counts(self):
        return dict(self._counts)

    def stats(self):
        """Constant-size detached totals over latest durable artifact events."""
        return deepcopy(self._stats)
