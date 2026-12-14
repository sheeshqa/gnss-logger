"""Presentation names and durable, exclusive conversion namespace claims."""
from datetime import datetime, timezone
import os
from pathlib import Path
import re

from ..session import write_new_json
from ..recording.schema import validate_record
from ..recording.layout import read_json, read_layout
from ..recording.contracts import utc
from ..capture.names import station_component


def _canonical_context(layout, manifest, artifact, source, terminal):
    station = station_component(manifest['parameters']['station']).upper()
    if terminal:
        connection = next((c for c in manifest['connections']
                           if c['connection_id'] == artifact['connection_id']), None)
        if connection is None:
            raise ValueError('Layout connection ownership mismatch')
        verified_model = connection['observed_model']
    else:
        verified_model = manifest['binding']['model']
    model = layout['model']
    if (layout['station'] != station or (model is not None and model != verified_model)
            or model not in (None, 'ZED-F9P', 'ZED-X20P')
            or (source.receiver_model is not None and source.receiver_model != verified_model)):
        raise ValueError('Layout station/model context mismatch')
    stamp = utc(layout['reference_utc']) if layout['reference_utc'] is not None else None
    model_token = model or 'UNKNOWN'
    base = station+'_'+model_token+'_'+(stamp.strftime('%Y%m%d_%H%M%S') if stamp else 'UNDATED')
    root, folder = Path(layout['user_root']), Path(layout['session_directory'])
    parent = root.resolve()/station/model_token
    parent = parent/stamp.strftime('%Y')/stamp.strftime('%m') if stamp else parent/'undated'
    suffix = folder.name[len(base):] if folder.name.startswith(base) else None
    if (layout['base'] != base or folder.resolve().parent != parent
            or suffix is None or (suffix and (re.fullmatch(r'_r[0-9]{3,}', suffix) is None
                                               or int(suffix[2:]) < 2))
            or layout['time_source'] != ('RAWX' if stamp else 'NONE')
            or layout['time_confidence'] != ('two_consistent_rawx' if stamp else 'UNDATED')
            or layout['commit_state'] != 'PROVISIONAL'):
        raise ValueError('Layout canonical naming context mismatch')
    return base


def owned_naming(source, runs_root):
    """Resolve presentation only after checking authoritative artifact ownership."""
    if not all(isinstance(value, str) and re.fullmatch(r'[a-f0-9]{32}', value)
               for value in (source.run_id, source.attempt_id, source.artifact_id)):
        return None
    directory = Path(runs_root)/source.run_id/'attempts'/source.attempt_id
    descriptor = directory/'layout.json'
    if not descriptor.exists():
        return None
    if descriptor.is_symlink() or not directory.resolve().is_relative_to(Path(runs_root).resolve()):
        raise ValueError('Layout metadata escapes runs_root')
    layout = read_layout(descriptor)
    if (not isinstance(layout, dict) or layout.get('schema_id') != 'gnss_logger.data_layout' or layout.get('schema_version') != 1
            or layout.get('run_id') != source.run_id or layout.get('attempt_id') != source.attempt_id
            or Path(layout['metadata_directory']).resolve() != directory.resolve()
            or Path(layout['manifest_path']).resolve() != (directory/'manifest.json').resolve()):
        raise ValueError('Layout descriptor ownership mismatch')
    terminal = (directory/'manifest.json').exists()
    manifest_path = directory/('manifest.json' if terminal else 'manifest.start.json')
    manifest = validate_record(read_json(manifest_path))
    if (manifest['run_id'] != source.run_id or manifest['attempt_id'] != source.attempt_id):
        raise ValueError('Manifest ownership mismatch')
    authoritative = next((a for a in manifest['artifacts'] if a['artifact_id'] == source.artifact_id), None)
    if authoritative is None and manifest['schema_version'] == 2:
        artifacts = Path(manifest['projection']['artifact_directory'])
        if not artifacts.resolve().is_relative_to(directory.resolve()):
            raise ValueError('Projection metadata escapes attempt')
        metadata = artifacts/(source.artifact_id+'.json')
        if metadata.is_symlink():
            raise ValueError('Artifact metadata must not be a symlink')
        authoritative = validate_record(read_json(metadata))
        if (authoritative['run_id'] != source.run_id or authoritative['attempt_id'] != source.attempt_id
                or (terminal and not any(a['kind'] == 'PRIMARY' and a['artifact_id'] == authoritative['journal_id']
                           and a['connection_id'] == authoritative['connection_id'] for a in manifest['artifacts']))):
            raise ValueError('Artifact is not owned by selected journal')
    matches = [a for a in layout['artifacts'] if a['artifact_id'] == source.artifact_id]
    if len(matches) != 1 or authoritative is None:
        raise ValueError('Layout artifact mapping missing or ambiguous')
    item = matches[0]
    if (item['role'] != authoritative['kind'] or type(item['index']) is not int or item['index'] < 1
            or (item['role'] == 'PRIMARY' and item['index'] != 1)):
        raise ValueError('Layout artifact role/index mismatch')
    base = _canonical_context(layout, manifest, authoritative, source, terminal)
    expected_stem = base + ('_primary_p001' if item['role'] == 'PRIMARY' else
                           ('_undated_' if item['role'] == 'UNDATED' else '_')+f"s{item['index']:03d}")
    expected_parent = Path(layout['session_directory'])/'ubx'/(
        'primary' if item['role'] == 'PRIMARY' else 'segments')
    if (item['stem'] != expected_stem or source.path.resolve().parent != expected_parent.resolve()
            or (source.path.stem != expected_stem and re.fullmatch(r'[a-f0-9]{32}', source.path.stem) is None)):
        raise ValueError('Layout canonical artifact stem/path mismatch')
    if not terminal:
        spans = item['source_ranges']
        if (len(spans) != 1 or spans[0]['journal_id'] != authoritative['journal_id']
                or spans[0]['start'] != authoritative['source_start']
                or spans[0]['end'] != authoritative['source_end']
                or Path(spans[0]['range_index']).resolve() != (directory/'projection-ranges.jsonl').resolve()):
            raise ValueError('Live layout source range ownership mismatch')
    if (authoritative['artifact_id'] != source.artifact_id or authoritative['state'] != 'CLOSED_COMPLETE'
            or item['state'] != 'CLOSED_COMPLETE'
            or any(item[key] != authoritative[key] for key in ('path', 'bytes', 'sha256'))
            or Path(item['path']).resolve() != source.path.resolve()
            or source.size != authoritative['bytes'] or source.sha256 != authoritative['sha256']):
        raise ValueError('Layout artifact differs from authoritative fingerprint')
    user_root, session = Path(layout['user_root']), Path(layout['session_directory'])
    if (not user_root.is_absolute() or not session.is_absolute()
            or not session.resolve().is_relative_to(user_root.resolve())
            or not source.path.resolve().is_relative_to(session.resolve())):
        raise ValueError('Layout artifact escapes session/user root')
    naming = dict(stem=item['stem'], role=item['role'], index=item['index'],
                  station=layout['station'], model=layout['model'], reference_utc=layout['reference_utc'],
                  user_root=str(user_root), session_directory=str(session),
                  original_source_path=str(source.path), descriptor_path=str(descriptor))
    _safe_stem(naming['stem'])
    return naming


def operation_parent(output_root, sources, started_utc):
    """One owned session mirrors its path; batches and external files stay neutral."""
    moment = datetime.fromisoformat(started_utc.replace('Z', '+00:00')).astimezone(timezone.utc)
    sessions = {(s.naming['user_root'], s.naming['session_directory'])
                for s in sources if s.naming is not None}
    if sources and len(sessions) == 1 and all(s.naming is not None for s in sources):
        user_root, session = next(iter(sessions))
        if Path(output_root).resolve() == Path(user_root).resolve():
            return Path(session)/'rinex'
        return Path(output_root)/Path(session).relative_to(Path(user_root))
    return Path(output_root)/('batches' if sessions else 'external')/moment.strftime('%Y')/moment.strftime('%m')


def output_stem(source):
    """External/legacy sources retain their exact stem, including spaces."""
    if source.naming is None:
        return source.path.stem
    return _safe_stem(source.naming['stem'])


def _safe_stem(stem):
    if (not isinstance(stem, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,199}', stem)
            or stem.split('_')[0].upper() in {'CON', 'PRN', 'AUX', 'NUL'}):
        raise ValueError('Unsafe source naming stem')
    return stem


def _namespace_comparison(path):
    # Windows realpath may retain the extended prefix when another process
    # creates a missing component mid-resolution. Normalize equivalent drive/
    # UNC spellings only; never strip arbitrary device namespace prefixes.
    value = str(path)
    if os.name == 'nt':
        if value[:8].upper() == '\\\\?\\UNC\\':
            value = '\\\\'+value[8:]
        elif value.startswith('\\\\?\\') and re.match(r'[A-Za-z]:[\\/]', value[4:]):
            value = value[4:]
    return Path(value)


def _namespace_guard(parent, trusted_root):
    root = _namespace_comparison(Path(trusted_root).resolve())
    parent = _namespace_comparison(Path(parent).absolute())
    if not parent.is_relative_to(root):
        raise ValueError('Operation namespace escapes output root')
    current = root
    for component in parent.relative_to(root).parts:
        current = current/component
        if (current.is_symlink() or getattr(current, 'is_junction', lambda: False)()
                or not _namespace_comparison(current.resolve()).is_relative_to(root)):
            raise ValueError('Operation namespace contains an alias or escapes output root')


def reserve_operation(parent, operation_id, started_utc, *, dry_run=False, trusted_root=None):
    """Never recycle claims, including claims whose output directory was removed.

    Exclusive claim creation arbitrates between processes. The subsequent mkdir
    also refuses an existing file, directory, symlink or junction namespace.
    """
    parent = Path(parent)
    trusted_root = Path(trusted_root).resolve() if trusted_root is not None else parent.resolve()
    _namespace_guard(parent, trusted_root)
    claims = parent/'.operation-claims'
    stamp = datetime.fromisoformat(started_utc.replace('Z', '+00:00')).astimezone(
        timezone.utc).strftime('%Y%m%d_%H%M%S')
    if not dry_run:
        parent.mkdir(parents=True, exist_ok=True)
        _namespace_guard(parent, trusted_root)
        if claims.is_symlink() or getattr(claims, 'is_junction', lambda: False)():
            raise ValueError('Operation claims directory must not be a symlink')
        claims.mkdir(exist_ok=True)
        _namespace_guard(claims, trusted_root)
    ordinal = 1
    if claims.exists():
        ordinal = max((int(p.stem[1:]) for p in claims.glob('o*.json')
                       if re.fullmatch(r'o[0-9]+', p.stem)), default=0)+1
    while True:
        directory = parent/f'convert_{stamp}_o{ordinal:03d}'
        claim = claims/f'o{ordinal:09d}.json'
        if dry_run:
            if not os.path.lexists(directory):
                return directory
        else:
            _namespace_guard(claims, trusted_root)
            try:
                write_new_json(claim, dict(schema_id='gnss_logger.conversion.claim',
                    schema_version=1, operation_id=operation_id, ordinal=ordinal,
                    directory=str(directory), started_utc=started_utc))
            except FileExistsError:
                ordinal += 1
                continue
            try:
                _namespace_guard(parent, trusted_root)
                directory.mkdir()
                return directory
            except FileExistsError:
                pass
        ordinal += 1
