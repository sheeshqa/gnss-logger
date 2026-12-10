"""Independent, isolated saved-UBX Stage 4.7d diagnostic evidence."""
from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime, timedelta
import hashlib
import json
import math
import struct
import subprocess
import shutil
import sys
import re
import time
from decimal import Decimal

ROOT = Path('C:/Users/user/AppData/Local/GNSS')
EXE = Path('C:/Users/user/Desktop/rtk2b/RTKLIB new/convbin.exe')
SHA = '6d10e7c09ee918b296ed899cceadd502b9ee308bd7e618a59b24a953b66107c5'
OUT = ROOT / 'reports/stage47d-native-20261204-01'
from stage47d_matrix import build_cases

def load(p):
    return json.loads(Path(p).read_text(encoding='utf-8'))

def write(p, obj):
    with Path(p).open('x', encoding='utf-8') as f:
        json.dump(obj, f, indent=2, allow_nan=False)

def fingerprint(p):
    h = hashlib.sha256()
    with Path(p).open('rb') as f:
        for b in iter(lambda: f.read(1048576), b''):
            h.update(b)
    return dict(bytes=Path(p).stat().st_size, sha256=h.hexdigest())

def excerpt(source, target):
    """Strict contiguous frames; [first RAWX, first RAWX+120s), no resync."""
    epochs, signals = [], defaultdict(Counter)
    start = end = first = None
    frames = 0
    with Path(source).open('rb') as f, Path(target).open('xb') as out:
        while True:
            offset = f.tell()
            head = f.read(6)
            if len(head) != 6 or head[:2] != b'\xb5\x62':
                raise ValueError('Non-frame source at '+str(offset))
            size = int.from_bytes(head[4:6], 'little')
            tail = f.read(size+2)
            if len(tail) != size+2:
                raise ValueError('Truncated UBX')
            a = b = 0
            for v in head[2:]+tail[:-2]:
                a = (a+v)&255
                b = (b+a)&255
            if tail[-2:] != bytes((a,b)):
                raise ValueError('Checksum at '+str(offset))
            payload = tail[:-2]
            if head[2:4] == b'\x02\x15':
                tow, week = struct.unpack_from('<dH', payload)
                t = week*604800+tow
                if first is None:
                    first, start = t, offset
                if t-first >= 120:
                    if t-first != 120:
                        raise ValueError('No exact 120s boundary')
                    end = offset
                    break
                if epochs and t <= epochs[-1]['gps_seconds']:
                    raise ValueError('Nonmonotonic RAWX')
                n = payload[11]
                if len(payload) != 16+32*n:
                    raise ValueError('RAWX size')
                epochs.append(dict(source_offset=offset, source_end=f.tell(), gps_week=week, tow=tow,
                    gps_seconds=t, gps_datetime=(datetime(1980,1,6)+timedelta(seconds=t)).isoformat()))
                for i in range(n):
                    row = payload[16+i*32:48+i*32]
                    pr, cp, dop = struct.unpack_from('<ddf', row)
                    gnss, sv, sig = row[20:23]
                    c = signals[f'{gnss}:{sig}']
                    c['measurements'] += 1
                    c['pseudorange_valid'] += bool(row[30]&1) and math.isfinite(pr)
                    c['phase_valid'] += bool(row[30]&2) and row[28]&15 != 15 and math.isfinite(cp)
                    c['doppler_finite'] += math.isfinite(dop)
            if start is not None:
                out.write(head+tail)
                frames += 1
    return dict(source=str(source), source_fingerprint=fingerprint(source), start_offset=start,
        end_offset_exclusive=end, duration_seconds=120, checksum_valid_frames=frames,
        excerpt=fingerprint(target), epochs=epochs, rawx_by_sigid=dict(signals),
        validity='PR: track&1 and finite; CP: track&2 and cpStdev&15 !=15 and finite; D: finite')

def parse_obs(path):
    """RINEX 3.02/3.04 fixed-width body parser, independent of production."""
    lines = Path(path).read_text(encoding='ascii').splitlines()
    if not lines or lines[0][:9].strip() not in ('3.02','3.04'):
        raise ValueError('Unsupported OBS version')
    if lines[0][20:21] != 'O' or lines[0][60:80].strip() != 'RINEX VERSION / TYPE':
        raise ValueError('Expected OBS header kind')
    codes, declared = {}, {}
    scale = None
    i = 0
    ended = False
    system = None
    while i < len(lines):
        line = lines[i]
        label = line[60:80].strip()
        if label == 'SYS / # / OBS TYPES':
            if line[0] != ' ':
                system = line[0]
                if system in codes:
                    raise ValueError('Duplicate system declaration')
                declared[system] = int(line[3:6])
                codes[system] = []
            if system is None:
                raise ValueError('Orphan observation type continuation')
            codes[system].extend(line[7:60].split())
        if label == 'TIME OF FIRST OBS':
            scale = line[48:51].strip()
        i += 1
        if label == 'END OF HEADER':
            ended = True
            break
    if not ended or not codes or scale != 'GPS' or any(len(codes[s]) != n or len(set(codes[s])) != n for s,n in declared.items()):
        raise ValueError('OBS header structure/time scale')
    counts, by_sv, by_epoch = Counter(), Counter(), Counter()
    nonfinite, blank = Counter(), Counter()
    hashes = {s:hashlib.sha256() for s in 'GREC'}
    epochs = []
    previous = None
    while i < len(lines):
        line = lines[i]; i += 1
        if not line.startswith('>'):
            raise ValueError('Expected epoch')
        parts = line[1:].split()
        if len(parts) < 8 or not re.fullmatch(r'\d{1,2}\.\d{7}', parts[5]):
            raise ValueError('Expected seven-digit GPS epoch')
        year, month, day, hour, minute = map(int, parts[:5])
        second = Decimal(parts[5])
        if not 0 <= second < 60:
            raise ValueError('Invalid GPS seconds')
        key = (datetime(year, month, day, hour, minute), second)
        if previous is not None and key <= previous:
            raise ValueError('Nonmonotonic GPS epochs')
        previous = key
        epoch = ' '.join(parts[:6])
        flag, n = map(int, parts[6:8])
        if flag not in (0,1) or n < 0:
            raise ValueError('Unsupported event flag')
        epochs.append(epoch)
        seen = set()
        for _ in range(n):
            if i >= len(lines):
                raise ValueError('Truncated observation records')
            line = lines[i]; i += 1
            sv = line[:3]; s = sv[0]
            if not re.fullmatch(r'[GRECJSI]\d{2}', sv) or sv in seen or s not in codes:
                raise ValueError('Duplicate/unknown SV')
            seen.add(sv)
            body = line[3:]
            needed = 16*len(codes[s])
            # Accept standard four-field continuation and unlimited-length RTKLIB records.
            while len(body) < needed and i < len(lines) and lines[i].startswith('   '):
                body = body.ljust(((len(body)+15)//16)*16)+lines[i][3:]
                i += 1
            if len(body) < needed:
                raise ValueError('Truncated observation fields')
            if body[needed:].strip():
                raise ValueError('Extra observation fields')
            for k, code in enumerate(codes[s]):
                field = body[k*16:(k+1)*16]
                value = field[:14].strip()
                if s in hashes:
                    hashes[s].update(json.dumps([epoch,flag,sv,code,field[:14],field[14:16]]).encode())
                if not value:
                    blank[s+':'+code] += 1
                    continue
                number = float(value.replace('D','E'))
                if not math.isfinite(number):
                    nonfinite[s+':'+code] += 1
                    continue
                counts[s+':'+code] += 1
                by_sv[sv+':'+code] += 1
                by_epoch[epoch+':'+s+':'+code] += 1
    return dict(version=lines[0][:9].strip(), time_system=scale, codes=codes, epochs=epochs,
        finite_fields=dict(counts), finite_by_sv=dict(by_sv), finite_by_gps_epoch=dict(by_epoch),
        nonfinite_fields=dict(nonfinite), blank_fields=dict(blank),
        hash_definition='Ordered GPS epoch/flag/SV/code/raw numeric field/LLI/SSI, including blank and nonfinite fields',
        numeric_lli_ssi_sha256={s:h.hexdigest() for s,h in hashes.items()},
        numeric_lli_sha256={s:h.hexdigest() for s,h in hashes.items()})

def validate_arguments(args, trace=False):
    """Deny unknown flags, extra positionals and every nonlocal output."""
    if not isinstance(args, list) or not args or any(not isinstance(a,str) or not a or '\x00' in a for a in args):
        raise ValueError('Invalid argv')
    allowed = {'-r','-v','-f','-mask','-y','-o','-n','-od','-os','-hr'}
    if trace:
        allowed.add('-trace')
    seen = Counter()
    j = 0
    while j < len(args)-1:
        flag = args[j]
        if flag not in allowed:
            raise ValueError('Unapproved converter option '+flag)
        seen[flag] += 1
        if flag != '-y' and seen[flag] > 1:
            raise ValueError('Duplicate option '+flag)
        if flag not in ('-od','-os'):
            if j+1 >= len(args)-1 or args[j+1].startswith('-'):
                raise ValueError('Missing option value')
            value = args[j+1]
            choices = {'-r':{'ubx'},'-v':{'3.02','3.04'},'-f':{'3','4','5'},
                '-o':{'output.obs'},'-n':{'output.nav'},'-y':{'J','S','I'},'-trace':{'2'}}
            if flag in choices and value not in choices[flag]:
                raise ValueError('Unsafe option value '+flag)
        j += 1 if flag in ('-od','-os') else 2
    if j != len(args)-1 or args[-1] != 'input.ubx' or any(seen[f] != 1 for f in ('-r','-v','-f','-o','-n')):
        raise ValueError('Unsafe local paths')

def run_case(receiver, case, clip, output=OUT, trace=False):
    folder = output / receiver / case['case_id']
    if not folder.resolve().is_relative_to(output.resolve()) or folder.resolve() == output.resolve():
        raise ValueError('Case outside evidence root')
    args = case['arguments']
    validate_arguments(args, trace=trace)
    folder.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(clip, folder/'input.ubx')
    (folder/'input.ubx').chmod(0o444)
    before = fingerprint(folder/'input.ubx')
    if fingerprint(EXE)['sha256'] != SHA:
        raise ValueError('Converter changed')
    result = dict(case=case, converter=fingerprint(EXE), argv=[str(EXE)]+args, cwd=str(folder), timed_out=False,
        trace_level=2 if trace else None, size_limit_bytes=8*1024*1024, size_limit_exceeded=False)
    with (folder/'stdout.bin').open('xb') as stdout, (folder/'stderr.bin').open('xb') as stderr:
        p = subprocess.Popen(result['argv'], cwd=folder, shell=False, stdout=stdout, stderr=stderr)
        result['pid'] = p.pid
        try:
            deadline = time.monotonic()+120
            while p.poll() is None:
                if sum(f.stat().st_size for f in folder.iterdir() if f.is_file() and f.name != 'input.ubx') > result['size_limit_bytes']:
                    result['size_limit_exceeded'] = True
                    p.kill()
                    break
                if time.monotonic() >= deadline:
                    raise subprocess.TimeoutExpired(result['argv'],120)
                time.sleep(0.02)
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            result['timed_out'] = True
            p.kill()
        finally:
            result['returncode'] = p.wait()
            result['reaped'] = p.returncode is not None
    result['input_unchanged'] = before == fingerprint(folder/'input.ubx') == fingerprint(clip)
    write(folder/'process.json', result)
    if result['returncode'] or result['timed_out'] or result['size_limit_exceeded'] or not result['input_unchanged']:
        raise ValueError('Converter failed '+str(folder))
    obs = parse_obs(folder/'output.obs')
    write(folder/'obs-analysis.json', obs)
    nav = folder/'output.nav'
    nav_counts = Counter(line[:1] for line in nav.read_text(encoding='ascii').splitlines() if len(line)>3 and line[0] in 'GRECJSI' and line[1:3].isdigit()) if nav.exists() else Counter()
    write(folder/'nav-analysis.json', dict(records=dict(nav_counts), fingerprint=fingerprint(nav) if nav.exists() else None,
        limitation='120-second clip may have incomplete ephemerides; separate from OBS evidence'))
    return obs

def main():
    OUT.mkdir(exist_ok=False)
    old = load(ROOT/'reports/stage47c-native-20261204-02/inventory-after.json')
    if len(old) != 93:
        raise ValueError('Expected protected93')
    protected = {r['path']:r['actual'] for r in old}
    for p in (EXE, ROOT/'conversion.local.toml'):
        protected.setdefault(str(p), fingerprint(p))
    def inventory():
        return {p:fingerprint(p) for p in protected}
    before = inventory()
    write(OUT/'inventory-before.json', before)
    summary = dict(schema='stage47d.diagnostic.v1', alternate_converter='BLOCKED: not selected; exact binary source commit unknown', cases={}, errors=[])
    try:
        if before != protected or fingerprint(EXE)['sha256'] != SHA:
            raise ValueError('Protected inventory changed since saved stage47c')
        setups = {}
        for receiver, op in [('X20P','1b59595597ce41a4bc5059bde9e2bdd8'),('F9P','1f23f5c4763f4ea3a454cde84f2eaffd')]:
            report_path = ROOT/f'data/rinex/conversion-{op}/conversion-{op}.json'
            report = load(report_path); segment = report['segments'][0]
            source = Path(segment['source']['path'])
            if fingerprint(source)['sha256'] != segment['source']['sha256']:
                raise ValueError('Saved source hash mismatch')
            folder = OUT/receiver; folder.mkdir()
            clip = folder/'excerpt.ubx'
            proof = excerpt(source, clip)
            write(folder/'excerpt-provenance.json', proof)
            clip.chmod(0o444)
            required = {'0','2','6'}
            if receiver == 'X20P' and not {'3:4','3:5','3:7'}.issubset(proof['rawx_by_sigid']):
                raise ValueError('X20P required sigids absent')
            if not required.issubset({s.split(':')[0] for s in proof['rawx_by_sigid']}):
                raise ValueError('GRE control signals absent')
            cases = build_cases(segment['args'][1:])
            write(folder/'saved-setup.json', dict(report=str(report_path), report_fingerprint=fingerprint(report_path), settings=report['settings'], original_argv=segment['args'], cases=cases))
            baseline = run_case(receiver,cases[0],clip)
            summary['cases'][receiver] = {'baseline':dict(finite_fields=baseline['finite_fields'])}
            setups[receiver] = (clip,cases,baseline)
        def c_count(obs):
            return sum(n for k,n in obs['finite_fields'].items() if k.startswith('C:'))
        summary['baseline_gate'] = c_count(setups['X20P'][2]) == 0 and c_count(setups['F9P'][2]) > 0
        write(OUT/'baseline-gate.json', summary)
        if not summary['baseline_gate']:
            raise ValueError('Baseline reproduction gate failed; variants not run')
        for receiver,(clip,cases,baseline) in setups.items():
            for case in cases[1:-1]:
                obs = run_case(receiver,case,clip)
                summary['cases'][receiver][case['case_id']] = dict(finite_fields=obs['finite_fields'],
                    gre_numeric_lli_equal={s:obs['numeric_lli_sha256'][s] == baseline['numeric_lli_sha256'][s] for s in 'GRE'},
                    gps_epochs_equal=obs['epochs'] == baseline['epochs'])
                print(receiver,case['case_id'],summary['cases'][receiver][case['case_id']],flush=True)
    except BaseException as e:
        summary['errors'].append(repr(e))
        raise
    finally:
        after = inventory()
        write(OUT/'inventory-after.json', after)
        summary['protected_inputs_unchanged'] = before == after
        summary['protected_count'] = len(before)
        write(OUT/'summary.json',summary)

if __name__ == '__main__':
    main()
