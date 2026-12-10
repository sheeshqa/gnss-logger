"""Prepare one-factor BeiDou cases only; deliberately no I/O or process launcher.

This module does not relax production Settings (RINEX 3.02), decode recordings,
create excerpts or execute convbin. Execution belongs to the separate evidence runner.
"""


def _position(arguments, flag):
    if arguments.count(flag) != 1:
        raise ValueError('Expected exactly one ' + flag)
    position = arguments.index(flag)
    if position + 1 >= len(arguments):
        raise ValueError('Missing value for ' + flag)
    return position


def build_cases(baseline_arguments):
    """Return independent argument vectors; never infer signal-code mappings."""
    if (not isinstance(baseline_arguments, (tuple, list))
            or not baseline_arguments
            or any(not isinstance(value, str) or not value or '\x00' in value
                   for value in baseline_arguments)):
        raise ValueError('Expected a nonempty argument vector')
    original = list(baseline_arguments)
    positions = {flag: _position(original, flag) for flag in ('-r', '-v', '-f', '-mask', '-o', '-n')}
    required = {'-r': 'ubx', '-v': '3.02', '-f': '4',
                '-o': 'output.obs', '-n': 'output.nav'}
    if any(original[positions[flag] + 1] != value for flag, value in required.items()):
        raise ValueError('Expected saved 3.02/-f 4 baseline with isolated local outputs')
    if original[-1] != 'input.ubx':
        raise ValueError('Expected immutable local input.ubx snapshot')
    masks = original[positions['-mask'] + 1].split(',')
    if 'CL6I' not in masks:
        raise ValueError('Saved baseline must explicitly request CL6I')
    cases = [dict(case_id='baseline', factor=None, arguments=original.copy(),
                  status='PREPARED_NOT_EXECUTED')]

    def replace(case_id, factor, flag, value):
        arguments = original.copy()
        arguments[positions[flag] + 1] = value
        cases.append(dict(case_id=case_id, factor=factor, arguments=arguments,
                          status='PREPARED_NOT_EXECUTED'))

    arguments = original.copy()
    start = positions['-mask']
    del arguments[start:start + 2]
    cases.append(dict(case_id='mask_none', factor='mask', arguments=arguments,
                      status='PREPARED_NOT_EXECUTED'))
    # Other systems stay unchanged; do not rename C6I or invent codes for 3:5/7.
    replace('mask_c6i_only', 'mask', '-mask',
            ','.join(mask for mask in masks if not mask.startswith('C') or mask == 'CL6I'))
    replace('frequency_3', 'frequency_count', '-f', '3')
    replace('frequency_5', 'frequency_count', '-f', '5')
    replace('rinex_304', 'rinex_version', '-v', '3.04')
    cases.append(dict(case_id='alternate_converter', factor='converter', arguments=None,
                      status='BLOCKED',
                      reason='Alternate executable, SHA256 and source/build provenance not selected'))
    return cases
