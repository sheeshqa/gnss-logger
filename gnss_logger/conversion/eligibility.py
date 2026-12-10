"""Shared, fail-closed admission for archives beside active recording data.

Explicit external inputs retain the legacy snapshot contract, not a claim that
an arbitrary external writer has closed them. Metadata grants closure only for
the exact registered path, ownership and fingerprint; names never grant it.
"""
from dataclasses import replace
from pathlib import Path
import json

from ..recording.contracts import identifier
from ..recording.layout import _unaliased, read_layout
from ..recording.schema import validate_record
from ..session import file_fingerprint
from .selection import Source
from .naming import owned_naming


class UnsafeSources(ValueError):
    def __init__(self, rows):
        self.rows=rows
        super().__init__('Unsafe conversion sources: '+ '; '.join(
            row['path']+': '+row['reason'] for row in rows))


def _read(path):
    return validate_record(json.loads(_unaliased(path).read_text(encoding='utf-8-sig')))


class Eligibility:
    def __init__(self, settings, recording_roots=(), protected_roots=()):
        self.settings=settings
        self.roots=tuple(dict.fromkeys(Path(p).absolute() for p in (settings.runs_root,*recording_roots)))
        self.protected=[Path(p).absolute() for p in protected_roots]
        self.contexts=[]
        for root in self.roots:
            self.protected.append(root)
            for directory in sorted(root.glob('*/attempts/*')):
                terminal=directory/'manifest.json'
                start=directory/'manifest.start.json'
                is_terminal=terminal.exists()
                if not is_terminal and not start.exists():
                    continue
                manifest=_read(terminal if is_terminal else start)
                for value in (directory.name,directory.parent.parent.name):
                    identifier(value)
                if (manifest['run_id']!=directory.parent.parent.name or manifest['attempt_id']!=directory.name
                        or Path(manifest['output_directory']).resolve()!=root.resolve()):
                    raise ValueError('Recording manifest directory ownership mismatch: '+str(directory))
                active=not is_terminal
                if active:
                    storage=manifest['extensions'].get('gnss_logger.recording',{}).get('storage_roots',{})
                    for value in storage.values():
                        if value is not None:
                            if not isinstance(value,str) or not Path(value).is_absolute():
                                raise ValueError('Invalid active recording storage root')
                            self.protected.append(Path(value))
                if active and manifest['schema_version']==2:
                    self.protected.append(Path(manifest['projection']['root']))
                descriptor=directory/'layout.json'
                if active and descriptor.exists():
                    layout=read_layout(_unaliased(descriptor))
                    if (layout['run_id']!=manifest['run_id'] or layout['attempt_id']!=manifest['attempt_id']
                            or Path(layout['metadata_directory']).resolve()!=directory.resolve()):
                        raise ValueError('Recording layout ownership mismatch')
                    self.protected.append(Path(layout['user_root']))
                self.contexts.append((directory,manifest,not active,root))

    def _proof(self, source):
        found=None
        ownership=None
        for directory,manifest,terminal,root in self.contexts:
            rows=list(manifest['artifacts']) if terminal else []
            if manifest['schema_version']==2:
                metadata=directory/'artifacts'
                if Path(manifest['projection']['artifact_directory']).resolve()!=metadata.resolve():
                    raise ValueError('Projection artifact directory ownership mismatch')
                for path in metadata.glob('*.json'):
                    if path.name.endswith(('.open.json','.failed.json')):
                        continue
                    row=_read(path)
                    if Path(row['path']).absolute()!=source.path.absolute():
                        continue
                    if (path.stem!=row['artifact_id'] or row['run_id']!=manifest['run_id']
                            or row['attempt_id']!=manifest['attempt_id']):
                        raise ValueError('Closed artifact metadata ownership mismatch')
                    if row['state']!='CLOSED_COMPLETE' or row['synced_sha256']!=row['sha256']:
                        raise ValueError('Derived artifact is not durably closed')
                    if terminal and not any(a['kind']=='PRIMARY' and a['artifact_id']==row['journal_id']
                            and a['connection_id']==row['connection_id'] for a in manifest['artifacts']):
                        raise ValueError('Closed artifact journal is not owned by manifest')
                    if not terminal:
                        # A start manifest alone cannot establish the matched connection.
                        matched=False
                        with _unaliased(directory/'events.jsonl').open('rb') as events:
                            for line in events:
                                if not line.endswith(b'\n'):
                                    break
                                event=validate_record(json.loads(line))
                                if (event['run_id']==row['run_id'] and event['attempt_id']==row['attempt_id']
                                        and event['connection_id']==row['connection_id']
                                        and event['kind']=='IDENTITY_CHECKED'
                                        and event['details']['identity_status']=='MATCHED'):
                                    matched=True
                        if not matched:
                            raise ValueError('Live artifact has no matched connection')
                    rows.append(row)
            for row in rows:
                if Path(row['path']).absolute()!=source.path.absolute():
                    continue
                if row['state']!='CLOSED_COMPLETE' or not row['sha256']:
                    raise ValueError('Artifact is not CLOSED_COMPLETE')
                if row['kind']=='PRIMARY' and (not terminal or manifest['state']!='STOPPED'
                        or manifest['integrity']!='VERIFIED'):
                    raise ValueError('PRIMARY requires a verified terminal manifest')
                candidate=replace(source,run_id=manifest['run_id'],attempt_id=manifest['attempt_id'],
                    artifact_id=row['artifact_id'],size=row['bytes'],sha256=row['sha256'],utc_day=row['utc_day'])
                naming=owned_naming(candidate,root)
                if naming is None:
                    allowed=directory/'primary' if row['kind']=='PRIMARY' else Path(manifest['projection']['root'])
                    if not candidate.path.resolve().is_relative_to(allowed.resolve()):
                        raise ValueError('Closed artifact path escapes owning root')
                if any(getattr(source,k) is not None and getattr(source,k)!=getattr(candidate,k)
                       for k in ('run_id','attempt_id','artifact_id','size','sha256','utc_day')):
                    raise ValueError('Supplied source ownership differs from closed metadata')
                if file_fingerprint(candidate.path)!=dict(bytes=candidate.size,sha256=candidate.sha256):
                    raise ValueError('Closed artifact fingerprint mismatch')
                identity=(candidate.run_id,candidate.attempt_id,candidate.artifact_id,candidate.size,candidate.sha256)
                if ownership is not None and ownership!=identity:
                    raise ValueError('Conflicting closed ownership for selected path')
                ownership=identity
                authority=dict(run_id=candidate.run_id,attempt_id=candidate.attempt_id,
                    artifact_id=candidate.artifact_id,kind=row['kind'],state=row['state'],
                    bytes=candidate.size,sha256=candidate.sha256,
                    manifest_path=str(directory/('manifest.json' if terminal else 'manifest.start.json')),
                    artifact_metadata_path=str(directory/'artifacts'/(row['artifact_id']+'.json'))
                        if row['kind']!='PRIMARY' else None,
                    recording_state=manifest['state'],recording_integrity=manifest['integrity'],
                    recording_exit_code=manifest['exit_code'])
                if source.run_id is None and source.artifact_id is None:
                    # Supplied external Source objects do not acquire presentation ownership.
                    candidate=replace(source,size=candidate.size,sha256=candidate.sha256,naming=None)
                else:
                    candidate=replace(candidate,naming=naming)
                found=(candidate,authority)
        return found

    def admit(self, sources, directory=None):
        unsafe=[]; accepted=[]; evidence=[]
        if directory is not None and Path(directory).is_dir():
            for p in Path(directory).iterdir():
                if p.name.lower().endswith('.ubx.part'):
                    unsafe.append(dict(path=str(p.absolute()),reason='Unfinished .ubx.part input'))
        for source in sources:
            path=source.path.absolute()
            try:
                _unaliased(path)
                if path.suffix.lower()!='.ubx' or not path.is_file() or path.stat().st_nlink!=1:
                    raise ValueError('Expected an unaliased, single-link regular .ubx file')
                stat=path.stat()
                identity=(stat.st_dev,stat.st_ino)
                if source.file_identity is not None and source.file_identity!=identity:
                    raise ValueError('Source filesystem identity changed since selection')
                proof=self._proof(source)
                proved,authority=proof if proof is not None else (None,None)
                if proved is None:
                    if any(path.resolve().is_relative_to(root.resolve()) for root in self.protected):
                        raise ValueError('No CLOSED_COMPLETE authority inside a recording namespace')
                    if source.run_id is not None and source.attempt_id is not None:
                        for value in (source.run_id,source.attempt_id):
                            identifier(value)
                        if any((root/source.run_id/'attempts'/source.attempt_id).exists() for root in self.roots):
                            raise ValueError('Owned source has no matching closed metadata')
                    fingerprint=file_fingerprint(path)
                    if source.size is not None and fingerprint!=dict(bytes=source.size,sha256=source.sha256):
                        raise ValueError('External source fingerprint changed since selection')
                    if fingerprint['bytes']==0:
                        # Preserve legacy per-segment reporting for empty external files.
                        accepted.append(source); evidence.append(dict(path=str(path),basis='INVALID_EXTERNAL'))
                        continue
                    proved=replace(source,size=fingerprint['bytes'],sha256=fingerprint['sha256'],naming=None,
                                   run_id=None,attempt_id=None,artifact_id=None)
                    basis='EXPLICIT_EXTERNAL_SNAPSHOT_ONLY'
                else:
                    basis='CLOSED_COMPLETE'
                current=path.stat()
                if (current.st_dev,current.st_ino,current.st_size,current.st_mtime_ns,current.st_nlink)!=(
                        stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns,stat.st_nlink):
                    raise ValueError('Source changed during eligibility verification')
                accepted.append(replace(proved,file_identity=identity))
                evidence.append(dict(path=str(path),basis=basis,bytes=proved.size,sha256=proved.sha256,
                                     authority=authority))
            except (OSError,ValueError,KeyError,TypeError) as error:
                unsafe.append(dict(path=str(path),reason=str(error)))
        if unsafe:
            raise UnsafeSources(unsafe)
        return tuple(accepted),evidence
