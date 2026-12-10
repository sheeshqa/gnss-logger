"""Resolve completed segments from Stage 2 manifests or explicit paths."""
from dataclasses import dataclass, replace
import json
from pathlib import Path
import re

from ..recording.schema import validate_record
from ..recording.contracts import utc
from .naming import owned_naming
from ..recording.layout import read_layout, _unaliased
from ..session import file_fingerprint


@dataclass(frozen=True)
class Source:
    path: Path
    run_id: str = None
    attempt_id: str = None
    artifact_id: str = None
    sha256: str = None
    size: int = None
    utc_day: str = None
    receiver_model: str = None
    naming: dict = None
    file_identity: tuple = None  # Transient admission identity, never a completion receipt.


def file_source(path, **metadata):
    _unaliased(path)
    if path.suffix.lower()!='.ubx' or path.is_symlink():
        raise ValueError('Expected a completed regular .ubx file: '+str(path))
    path = path.resolve(strict=True)
    if path.suffix.lower()!='.ubx' or not path.is_file() or path.stat().st_size==0:
        raise ValueError('Missing or empty completed UBX: '+str(path))
    return Source(path,**metadata)


def checked_path(raw, root):
    path = Path(raw)
    if not path.is_absolute() or not path.resolve().is_relative_to(root.resolve()):
        raise ValueError('Manifest path lies outside configured root: '+str(path))
    return path


def selected_file(path, runs_root, *, allow_invalid=False):
    """Only a registered, exact sidecar mapping can promote a file-picker input.

    Unknown or forged locators remain external. Once registered ownership is
    proven, a changed source fingerprint is an error rather than an escape hatch.
    """
    try:
        source = file_source(path)
    except ValueError:
        if allow_invalid:
            return Source(path.absolute())  # Batch validation reports each bad input separately.
        raise
    sidecar = next((p/'session.json' for p in source.path.parents if (p/'session.json').exists()), None)
    if sidecar is None or sidecar.is_symlink():
        return source
    try:
        layout = read_layout(sidecar)
        if (not isinstance(layout, dict) or layout.get('schema_id') != 'gnss_logger.data_layout'
                or type(layout.get('schema_version')) is not int or layout['schema_version'] != 1):
            return source
        owners = {key: layout[key] for key in ('run_id', 'attempt_id')}
        if any(not isinstance(value, str) or re.fullmatch(r'[a-f0-9]{32}', value) is None
               for value in owners.values()):
            return source
        expected = Path(runs_root).resolve()/owners['run_id']/'attempts'/owners['attempt_id']
        if (not Path(layout['metadata_directory']).is_absolute()
                or Path(layout['metadata_directory']).resolve() != expected
                or not expected.resolve().is_relative_to(Path(runs_root).resolve())
                or Path(layout['session_directory']).resolve() != sidecar.parent.resolve()):
            return source
        matches = [a for a in layout['artifacts'] if Path(a['path']).is_absolute()
                   and Path(a['path']).resolve() == source.path]
        if len(matches) != 1:
            return source
        item = matches[0]
        candidate = replace(source, **owners, artifact_id=item['artifact_id'],
                            size=item['bytes'], sha256=item['sha256'])
        naming = owned_naming(candidate, runs_root)
        if naming is None:
            return source
        if naming['role'] != 'PRIMARY':
            row = read(expected/'artifacts'/(candidate.artifact_id+'.json'))
            candidate = replace(candidate, utc_day=row['utc_day'])
    except (OSError, ValueError, KeyError, TypeError):
        return source
    if file_fingerprint(source.path) != dict(bytes=candidate.size, sha256=candidate.sha256):
        raise ValueError('Selected owned source differs from authoritative fingerprint')
    return replace(candidate, naming=naming)


def read(path):
    return validate_record(json.loads(path.read_text(encoding='utf-8-sig')))


def select(settings, input_path=None, run_id=None):
    if input_path is not None:
        path = Path(input_path)
        if not path.is_dir():
            return [selected_file(path, settings.runs_root)]
        files = sorted((p for p in path.iterdir() if p.suffix.lower()=='.ubx'),
                       key=lambda p:p.name.casefold())
        if not files:
            raise ValueError('Directory contains no completed .ubx files')
        return [selected_file(p, settings.runs_root, allow_invalid=True) for p in files]
    if run_id and not re.fullmatch(r'[a-f0-9]{32}',run_id):
        raise ValueError('run_id must be a lowercase UUID hex string')
    pattern = (run_id or '*')+'/attempts/*/manifest.json'
    candidates = []
    for path in settings.runs_root.glob(pattern):
        if not path.resolve().is_relative_to(settings.runs_root.resolve()):
            raise ValueError('Manifest escapes runs_root')
        manifest = read(path)
        if manifest['run_id']!=path.parents[2].name or manifest['attempt_id']!=path.parent.name:
            raise ValueError('Manifest identifiers disagree with its directory')
        if (manifest['state']=='STOPPED' and manifest['exit_code']==0
                and manifest['integrity']=='VERIFIED'):
            candidates.append((utc(manifest['ended_utc']),str(path),manifest,path.parent))
    if not candidates:
        raise ValueError('No successful terminal manifest. Use --input for archived UBX')
    _, _, manifest, directory = max(candidates,key=lambda item:item[:2])
    owners = dict(run_id=manifest['run_id'],attempt_id=manifest['attempt_id'])
    if manifest['schema_version']==2:
        projection = manifest['projection']
        artifacts = checked_path(projection['artifact_directory'],directory)
        rows = []
        for path in artifacts.glob('*.json'):
            if path.name.endswith(('.open.json','.failed.json')):
                continue
            row = read(checked_path(str(path),artifacts))
            if (row['schema_id']!='gnss_logger.stage2.artifact' or
                row['state']!='CLOSED_COMPLETE' or path.stem!=row['artifact_id'] or
                any(row[k]!=v for k,v in owners.items())):
                raise ValueError('Unexpected artifact metadata: '+str(path))
            if not any(a['kind']=='PRIMARY' and a['artifact_id']==row['journal_id']
                       and a['connection_id']==row['connection_id'] for a in manifest['artifacts']):
                raise ValueError('Artifact is not owned by the selected primary journal')
            rows.append(row)
        if len(rows)!=projection['verified_artifacts'] or not rows:
            raise ValueError('Completed projection artifact count mismatch')
        rows.sort(key=lambda row:row['source_start'])
        root = settings.daily_root
    else:
        rows = [a for a in manifest['artifacts'] if a['kind']=='PRIMARY'
                and a['state']=='CLOSED_COMPLETE']
        root = directory
    if not rows:
        raise ValueError('No completed UBX artifacts in selected manifest')
    models = {c['connection_id']:c['observed_model'] for c in manifest['connections']}
    sources = [Source(Path(row['path']),**owners,artifact_id=row['artifact_id'],
                        sha256=row['sha256'],size=row['bytes'],utc_day=row['utc_day'],
                        receiver_model=models.get(row['connection_id'])) for row in rows]
    result = []
    for source in sources:
        naming = owned_naming(source, settings.runs_root)
        if naming is None:
            checked_path(str(source.path), root)
        result.append(replace(source, naming=naming))
    return result
