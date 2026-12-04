"""Bounded epoch evidence; validation never implies publication."""
import json
from pathlib import Path

from .results import existing, identity, SUCCESS, OBS_ONLY

KEYS = ('rawx_epochs', 'validated_obs_epochs', 'published_obs_epochs')
OUTCOMES = frozenset(('SUCCESS', 'SUCCESS_WITH_WARNINGS', 'ALREADY_CONVERTED',
    'OBS_ONLY', 'OBS_ONLY_INCOMPLETE_NAVIGATION', 'INCOMPLETE_NAVIGATION',
    'CONFLICT', 'INTERRUPTED', 'FAILED', 'CANCELLED', 'SKIPPED', 'DRY_RUN', 'NOT_RUN'))


def validate(evidence):
    if not isinstance(evidence, dict) or set(evidence) != set(KEYS):
        raise ValueError('Invalid epoch evidence')
    for value in evidence.values():
        if value is not None and (type(value) is not int or not 0 <= value <= 2**53-1):
            raise ValueError('Epoch counts must be nonnegative safe integers')
    return evidence


def _count(value):
    return value if type(value) is int and 0 <= value <= 2**53-1 else None


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _published_epochs(report, segment, source):
    """Re-read the commit marker and fingerprint outputs outside worker locks."""
    receipt = Path(segment['result_path'])
    if not receipt.is_absolute() or receipt.is_symlink():
        raise ValueError('Missing regular absolute result receipt')
    value = json.loads(receipt.read_text(encoding='utf-8'))
    key = value['identity']
    expected_source = (dict(sha256=source.sha256, bytes=source.size) if source is not None
                       else segment['source'])
    if (key['source_sha256'] != expected_source['sha256']
            or key['source_bytes'] != expected_source['bytes']):
        raise ValueError('Result receipt source identity differs')
    # Production reports carry the full conversion identity as well.
    if all(name in report for name in ('settings', 'converter')) and 'args' in segment:
        from types import SimpleNamespace
        settings = SimpleNamespace(**report['settings'])
        # The engine records global strict settings in the operation report,
        # then applies the verified reset exception only to this segment.
        if _mapping(segment.get('reset_policy')).get('applied') is True:
            settings.allow_obs_without_nav = True
        if identity(settings, segment, report['converter']) != key:
            raise ValueError('Result receipt conversion identity differs')
    outputs = segment['published_outputs']
    if any(not isinstance(path, str) or not Path(path).is_absolute()
           for path in outputs.values()):
        raise ValueError('Published outputs require absolute paths')
    committed = existing(receipt, key, outputs)
    if (committed is None or committed['output_fingerprints'] != segment['output_fingerprints']
            or (segment.get('status') != 'ALREADY_CONVERTED'
                and segment.get('status') != committed['status'])):
        raise ValueError('Published OBS receipt or output fingerprint differs')
    epochs = _count(committed['validation']['obs']['epochs'])
    if epochs is None or epochs != _count(_mapping(segment.get('validation')).get('obs', {}).get('epochs')):
        raise ValueError('Published OBS epoch evidence differs from receipt')
    return epochs


def from_report(report, *, source=None, errors=None):
    """Malformed counts stay unknown; failed commit claims are surfaced to callers."""
    segments = report.get('segments', [])
    if not segments:
        return dict.fromkeys(KEYS)
    if len(segments) != 1:
        raise ValueError('Auto conversion requires one segment')
    segment = segments[0]
    obs = _mapping(_mapping(segment.get('validation')).get('obs'))
    published = _mapping(segment.get('published_outputs')).get('obs')
    published_epochs = 0
    if published and report.get('status') in SUCCESS | {OBS_ONLY}:
        try:
            published_epochs = _published_epochs(report, segment, source)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            published_epochs = None
            if errors is not None:
                errors.append('Auto publication evidence invalid: '+str(error)[:1800])
    rawx = _mapping(segment.get('source')).get('rawx_epochs')
    validated = obs.get('epochs')
    if errors is not None:
        for name, value in (('RAWX', rawx), ('validated OBS', validated)):
            if value is not None and _count(value) is None:
                errors.append('Auto epoch evidence invalid: '+name+' count is not a nonnegative safe integer')
    return dict(rawx_epochs=_count(rawx), validated_obs_epochs=_count(validated),
                published_obs_epochs=published_epochs)


def empty_stats():
    return dict(artifacts=0, outcomes={}, epochs=dict.fromkeys(KEYS, 0),
                epoch_evidence_artifacts=dict.fromkeys(KEYS, 0))


def account(stats, row, sign):
    stats['artifacts'] += sign
    outcome = row['outcome']
    if outcome is not None:
        outcome = outcome if outcome in OUTCOMES else 'OTHER'
        count = stats['outcomes'].get(outcome, 0) + sign
        if count:
            stats['outcomes'][outcome] = count
        else:
            stats['outcomes'].pop(outcome, None)
    for key, value in row.get('epoch_evidence', {}).items():
        if value is not None:
            stats['epochs'][key] += sign * value
            stats['epoch_evidence_artifacts'][key] += sign
