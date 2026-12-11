"""Run an external convbin on an isolated snapshot and publish validated files."""
from collections import Counter
from contextlib import nullcontext
from dataclasses import asdict, replace
from datetime import datetime
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import uuid

from ..capture.framing import Framer
from ..device.ubx import rawx, sfrbx
from ..session import file_fingerprint
from ..recording.layout import _unaliased
from .config import COMBINED, GNSS, GROUPS, MASKS, SIGNALS
from .rinex import observations, navigation
from .results import OBS_ONLY, commit, existing, identity, legacy
from .naming import output_stem
from .reset_policy import evaluate, epoch_digest_update, rawx_ticks, stable_evidence, verify_obs


def check_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise KeyboardInterrupt('Conversion cancelled')


def invoke(args, cwd, timeout, cancel=None):
    # convbin can write progress for every epoch. Limit the size retained in JSON.
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        try:
            check_cancel(cancel)
            if cancel is None:
                result = subprocess.run(args,cwd=cwd,shell=False,stdin=subprocess.DEVNULL,
                                        stdout=stdout,stderr=stderr,timeout=timeout)
                code=result.returncode
                check_cancel(cancel)
            else:
                process = subprocess.Popen(args,cwd=cwd,shell=False,stdin=subprocess.DEVNULL,
                                           stdout=stdout,stderr=stderr)
                deadline = time.monotonic()+timeout
                try:
                    while True:
                        check_cancel(cancel)
                        remaining = deadline-time.monotonic()
                        if remaining <= 0:
                            raise subprocess.TimeoutExpired(args, timeout)
                        try:
                            code = process.wait(timeout=min(.05, remaining))
                            break
                        except subprocess.TimeoutExpired:
                            pass
                finally:
                    if process.poll() is None:
                        process.kill()
                    process.wait()
        except subprocess.TimeoutExpired:
            code=None
        logs={}
        for name, handle in (('stdout',stdout),('stderr',stderr)):
            size=handle.tell()
            handle.seek(max(0,size-65536))
            logs[name]=handle.read().decode('utf-8',errors='replace')
            logs[name+'_truncated']=size>65536
        return dict(returncode=code,timed_out=code is None,**logs)


def probe(settings, identity, cancel=None, *, invoke_call=None):
    runner = invoke_call or invoke
    exe=settings.executable
    if not exe.is_file():
        raise ValueError('convbin executable not found: '+str(exe))
    if exe.suffix.lower() in ('.cmd','.bat'):
        raise ValueError('Select a native convbin executable, not a shell wrapper')
    identity.update(path=str(exe),**file_fingerprint(exe))
    with tempfile.TemporaryDirectory(prefix='gnss-convbin-probe-') as cwd:
        help_result=runner([str(exe)],cwd,10, **({'cancel':cancel} if cancel is not None else {}))
        help_text=help_result['stdout']+'\n'+help_result['stderr']
        if not re.search(r'(?m)^\s+-mask\b',help_text):
            help_result=runner([str(exe),'--help'],cwd,10, **({'cancel':cancel} if cancel is not None else {}))
            help_text=help_result['stdout']+'\n'+help_result['stderr']
        options=set(re.findall(r'(?m)^\s+(-[a-z][a-z0-9-]*)(?=\s|$)',help_text))
        identity.update(help=help_result,options=sorted(options))
        required={'-r','-v','-f','-mask','-y'}
        if settings.obs:
            required.add('-o')
            required.update({'D':'-od','S':'-os'}[c] for c in settings.observations if c in 'DS')
            if settings.receiver_model:
                required.add('-hr')
        if settings.nav:
            required.add('-n')
        missing=sorted(required-options)
        if missing or not re.search(r'\bubx\b',help_text,re.I):
            raise ValueError('Unsupported convbin interface. Missing: '+', '.join(missing or ['UBX']))
        # Some older builds print help for this unknown switch.
        try:
            version=runner([str(exe),'--version'],cwd,10, **({'cancel':cancel} if cancel is not None else {}))
            version_text=(version['stdout']+'\n'+version['stderr']).strip()
            identity['version']=version_text if (version['returncode']==0
                and len(version_text.splitlines())==1 and 'rtklib' in version_text.lower()) else None
        except subprocess.TimeoutExpired:
            identity['version']=None


def command(settings, source, options):
    model=settings.receiver_model or source.receiver_model
    args=[str(settings.executable),'-r','ubx','-v',settings.version,
          '-f',str(max(MASKS[mask] for mask in settings.masks))]
    args.extend(('-mask',','.join(sorted(settings.masks))))
    for system in 'GRECJSI':
        if system not in settings.systems:
            args.extend(('-y',system))
    if settings.obs:
        args.extend(('-o','output.obs'))
        args.extend({'D':'-od','S':'-os'}[c] for c in settings.observations if c in 'DS')
        if model:
            if '-hr' in options:
                args.extend(('-hr','UNKNOWN/'+model+'/UNKNOWN'))
            elif settings.receiver_model:
                raise ValueError('convbin lacks requested -hr receiver header option')
    if settings.nav:
        args.extend(('-n','output.nav'))
    return args+['input.ubx']


def snapshot(source, target):
    """Fingerprint/decode source; target=None performs a read-only recovery scan."""
    _unaliased(source.path)
    framer=Framer()
    digest=hashlib.sha256()
    signals=Counter()
    nav=Counter()
    epochs=0
    reset_epochs=usable_time_epochs=usable_measurement_epochs=0
    epoch_digest=hashlib.sha256()
    opaque=0
    invalid=0
    scanned_bytes=0
    with source.path.open('rb') as incoming, \
            (target.open('xb') if target is not None else nullcontext(None)) as outgoing:
        before=os.fstat(incoming.fileno())
        if source.file_identity is not None and (before.st_dev,before.st_ino)!=source.file_identity:
            raise ValueError('Source filesystem identity changed before snapshot')
        if before.st_nlink!=1:
            raise ValueError('Snapshot source must have a single filesystem link')
        while block:=incoming.read(16384):
            if outgoing is not None and outgoing.write(block)!=len(block):
                raise OSError('Short write while creating immutable conversion snapshot')
            scanned_bytes+=len(block)
            digest.update(block)
            for _, original, frame in framer.feed(block):
                if frame is None:
                    opaque+=len(original)
                elif frame[:2]==(2,0x15):
                    try:
                        epoch=rawx(frame[2])
                        epochs+=1
                        reset_epochs+=int(epoch['clock_reset'])
                        usable_time_epochs+=int(epoch['leap_seconds_valid']
                            and 1024 <= epoch['week'] <= 8191 and -64 <= epoch['leap_seconds'] <= 64)
                        usable_measurement_epochs+=int(any(m['code_valid'] or m['phase_valid']
                                                          for m in epoch['measurements']))
                        epoch_digest_update(epoch_digest,rawx_ticks(epoch))
                        for m in epoch['measurements']:
                            if m['code_valid'] or m['phase_valid']:
                                signals[(m['gnss_id'],m['sig_id'])]+=1
                    except ValueError:
                        invalid+=1
                elif frame[:2]==(2,0x13):
                    try:
                        nav[sfrbx(frame[2])['gnss_id']]+=1
                    except ValueError:
                        invalid+=1
        after=os.fstat(incoming.fileno())
        _unaliased(source.path)
        current=source.path.stat()
        def stamp(value):
            return (value.st_dev,value.st_ino,value.st_size,value.st_mtime_ns,value.st_nlink)
        # Windows path-stat and handle-stat can expose different legacy ctime
        # meanings; compare ctime only between observations of the same handle.
        if (stamp(before)!=stamp(after) or before.st_ctime_ns!=after.st_ctime_ns
                or stamp(after)!=stamp(current)):
            raise ValueError('Source identity/content changed during snapshot')
    size=target.stat().st_size if target is not None else scanned_bytes
    sha=digest.hexdigest()
    if not size or (source.size is not None and (size!=source.size or sha!=source.sha256)):
        raise ValueError('Source differs from completed artifact fingerprint')
    return dict(bytes=size,sha256=sha,rawx_epochs=epochs,opaque_bytes=opaque,
                rawx_clock_reset_epochs=reset_epochs,rawx_usable_time_epochs=usable_time_epochs,
                rawx_usable_measurement_epochs=usable_measurement_epochs,
                rawx_gps_epoch_sha256=epoch_digest.hexdigest(),
                tail_bytes=len(framer.tail()[1]),decode_errors=invalid,
                rawx_signals={f'{g}:{s}':n for (g,s),n in signals.items()},
                sfrbx_systems={GNSS[g]:n for g,n in nav.items() if g in GNSS})


def stage_report(settings, source, root, options):
    outputs={key:str(root/(output_stem(source)+'.'+key)) for key in ('obs','nav')
             if getattr(settings,key)}
    work=root/('.convbin-'+uuid.uuid4().hex)
    return dict(source={**asdict(source),'path':str(source.path)},outputs=outputs,
                cwd=str(work),args=command(settings,source,options) if options is not None else [],
                validation={},published_outputs={},warnings=[],errors=[],
                epoch_counts=dict(rawx=None,validated_obs=0,published_obs=0))


def convert(settings, source, report, dry_run, engine, cancel=None, *, invoke_call=None,
            auto_reset_obs_without_nav=False):
    check_cancel(cancel)
    _unaliased(source.path)
    stat=source.path.stat()
    if stat.st_nlink!=1 or (source.file_identity is not None
            and (stat.st_dev,stat.st_ino)!=source.file_identity):
        raise ValueError('Source filesystem identity changed before conversion')
    report.setdefault('epoch_counts',dict(rawx=None,validated_obs=0,published_obs=0))
    if auto_reset_obs_without_nav:
        settings=replace(settings,allow_obs_without_nav=False)
        report['reset_policy']=dict(policy='auto-reset-only/v1',applied=False,
                                    reason='not_scanned',evidence={})
    work=Path(report['cwd'])
    outputs={key:Path(value) for key,value in report['outputs'].items()}
    report['status']='FAILED'
    if source.path.suffix.lower()!='.ubx' or source.path.is_symlink() or not source.path.is_file():
        raise ValueError('Expected a completed regular .ubx file: '+str(source.path))
    receipt=work.parent/(output_stem(source)+'.conversion.json')
    occupied=os.path.lexists(receipt) or any(os.path.lexists(path) for path in outputs.values())
    if dry_run or occupied:
        fingerprint=file_fingerprint(source.path)
        if not fingerprint['bytes']:
            raise ValueError('Empty UBX: '+str(source.path))
        if source.size is not None and fingerprint!=dict(bytes=source.size,sha256=source.sha256):
            raise ValueError('Source differs from completed artifact fingerprint')
        report['source'].update(fingerprint)
    if occupied:
        if auto_reset_obs_without_nav and not dry_run:
            with tempfile.TemporaryDirectory(prefix='gnss-reset-proof-',dir=work.parent) as folder:
                scan=snapshot(source,Path(folder)/'input.ubx')
                report['source'].update(scan)
                report['epoch_counts']['rawx']=scan['rawx_epochs']
                if scan['opaque_bytes'] or scan['tail_bytes'] or scan['decode_errors']:
                    raise ValueError('UBX contains opaque, incomplete or undecodable data')
                report['reset_policy']=evaluate(settings,source,scan,cancel)
                if report['reset_policy']['applied']:
                    settings=replace(settings,allow_obs_without_nav=True)
        check_cancel(cancel)
        if not engine:
            try:
                probe(settings,engine, **({'cancel':cancel} if cancel is not None else {}),
                      **({'invoke_call':invoke_call} if invoke_call is not None else {}))
            except BaseException:
                engine.clear()
                raise
        report['args']=command(settings,source,engine['options'])
        key=identity(settings,report,engine)
        prior=existing(receipt,key,report['outputs'])
        result_path=str(receipt)
        if prior is None and not os.path.lexists(receipt):
            prior,result_path=legacy(work.parent,key,report['outputs'])
        if prior is None:
            report['status']='CONFLICT'
            report['errors'].append('Existing output without a matching verified conversion result')
        else:
            if auto_reset_obs_without_nav and report['reset_policy']['applied'] and prior['status']==OBS_ONLY:
                verify_obs(Path(prior['published_outputs']['obs']),prior['validation']['obs'],scan)
            check_cancel(cancel)
            report.update(status=OBS_ONLY if prior['status']==OBS_ONLY else 'ALREADY_CONVERTED',result_path=result_path,
                          outputs=prior['published_outputs'].copy(),
                          published_outputs=prior['published_outputs'],
                          output_fingerprints=prior['output_fingerprints'],
                          validation=prior['validation'],warnings=prior['warnings'])
            prior_source=prior.get('source',{})
            if report['epoch_counts']['rawx'] is None:
                report['epoch_counts']['rawx']=prior_source.get('rawx_epochs')
            if report['epoch_counts']['rawx'] is not None:
                report['source']['rawx_epochs']=report['epoch_counts']['rawx']
            report['epoch_counts'].update(validated_obs=prior['validation'].get('obs',{}).get('epochs',0),
                published_obs=prior['validation'].get('obs',{}).get('epochs',0) if 'obs' in prior['published_outputs'] else 0)
            if prior['status']==OBS_ONLY:
                report['missing_outputs']=prior['missing_outputs']
                report['requested_outputs']=prior['requested_outputs']
        return
    if dry_run:
        report['status']='DRY_RUN'
        return
    with tempfile.TemporaryDirectory(prefix=work.name+'-',dir=work.parent) as folder:
        work=Path(folder)
        report['cwd']=folder
        fingerprint=snapshot(source,work/'input.ubx')
        check_cancel(cancel)
        report['source'].update(fingerprint)
        report['epoch_counts']['rawx']=fingerprint['rawx_epochs']
        if fingerprint['opaque_bytes'] or fingerprint['tail_bytes'] or fingerprint['decode_errors']:
            raise ValueError('UBX contains opaque, incomplete or undecodable data')
        if auto_reset_obs_without_nav:
            report['reset_policy']=evaluate(settings,source,fingerprint,cancel)
            if report['reset_policy']['applied']:
                settings=replace(settings,allow_obs_without_nav=True)
        if not fingerprint['rawx_epochs'] and source.utc_day is None:
            if file_fingerprint(source.path)!=dict(bytes=fingerprint['bytes'],sha256=fingerprint['sha256']):
                raise ValueError('Source changed during conversion')
            report.update(status='SKIPPED',skip_reason='no_rawx_undated_control_only',outputs={})
            return
        if settings.obs and not fingerprint['rawx_signals']:
            raise ValueError('UBX has no usable RAWX measurements for OBS')
        if not engine:
            try:
                probe(settings,engine, **({'cancel':cancel} if cancel is not None else {}),
                      **({'invoke_call':invoke_call} if invoke_call is not None else {}))
            except BaseException:
                engine.clear()
                raise
        report['args']=command(settings,source,engine['options'])
        if file_fingerprint(settings.executable)!=dict(bytes=engine['bytes'],sha256=engine['sha256']):
            raise ValueError('convbin executable changed after compatibility check')
        report['process']=(invoke_call or invoke)(report['args'],work,settings.timeout_s,
                                 **({'cancel':cancel} if cancel is not None else {}))
        if report['process']['timed_out']:
            raise ValueError('convbin timed out after '+str(settings.timeout_s)+' seconds')
        if report['process']['returncode']!=0:
            raise ValueError('convbin returned a nonzero exit code')
        if file_fingerprint(source.path)!=dict(bytes=fingerprint['bytes'],sha256=fingerprint['sha256']):
            raise ValueError('Source changed during conversion')
        if file_fingerprint(settings.executable)!=dict(bytes=engine['bytes'],sha256=engine['sha256']):
            raise ValueError('convbin executable changed during conversion')
        checks=report['validation']
        warnings=report['warnings']
        for key in outputs:
            if (work/('output.'+key)).is_symlink():
                raise ValueError('convbin output must be a regular file')
        if settings.obs:
            obs=checks['obs']=observations(work/'output.obs',settings.interval_s)
            report['epoch_counts']['validated_obs']=obs['epochs']
            requested=set(settings.masks)
            emitted={code[0]+code[2:] for code in obs['signals']}
            # Some RINEX 3.02 builds label B1I as 1I in the output.
            emitted={('C2I' if code=='C1I' else code) for code in emitted}
            if (any(code[1] not in settings.observations for code in obs['signals'])
                    or emitted-{mask[0]+mask[2:] for mask in requested}):
                raise ValueError('OBS contains types or signals outside the requested profile')
            expected=set()
            unknown=[]
            available_groups=set()
            for key in fingerprint['rawx_signals']:
                g,s=map(int,key.split(':'))
                if GNSS.get(g) not in settings.systems:
                    continue
                known=SIGNALS.get((g,s))
                if known:
                    system,code,slot=known
                    alternatives={system+'L'+code,system+'L'+COMBINED.get((system,code),code)}
                    selected=alternatives & requested
                    if selected:
                        available_groups.add(GROUPS[slot-1])
                        expected.add(tuple(sorted(mask[0]+mask[2:] for mask in selected)))
                else:
                    unknown.append(key)
            missing=['/'.join(codes) for codes in sorted(expected) if not emitted.intersection(codes)]
            if missing:
                warnings.append('Requested source signals missing in OBS: '+', '.join(missing))
            if unknown:
                warnings.append('Source RAWX signals outside the supported RINEX 3.02 profile: '+', '.join(unknown))
            absent=sorted(set(settings.groups)-available_groups)
            if absent:
                warnings.append('No usable source measurements for requested groups: '+', '.join(absent))
            missing_types=sorted(set(settings.observations)-{code[1] for code in obs['signals']})
            if missing_types:
                warnings.append('Requested observation types absent: '+', '.join(missing_types))
            if obs['gaps'] or obs['nonmonotonic_epochs'] or obs['epochs']!=fingerprint['rawx_epochs']:
                warnings.append('OBS epoch continuity/count differs from nominal RAWX stream. Original segments preserved.')
        missing_nav=False
        if settings.nav and settings.obs and settings.allow_obs_without_nav:
            try:
                (work/'output.nav').stat()
            except FileNotFoundError:
                missing_nav=True
        if missing_nav:
            if auto_reset_obs_without_nav:
                if any(p.name not in {'input.ubx','output.obs'} and p.is_file() and p.stat().st_size
                       for p in work.iterdir()):
                    report['status']='INCOMPLETE_NAVIGATION'
                    report['errors'].append('NAV missing with auxiliary converter files; navigation coverage uncertain')
                    return
                verify_obs(work/'output.obs',checks['obs'],fingerprint)
                # Metadata/ranges may have changed while the converter ran.
                proof=evaluate(settings,source,fingerprint,cancel)
                if not proof['applied'] or stable_evidence(proof) != stable_evidence(report['reset_policy']):
                    raise ValueError('Reset authority changed during conversion')
                report['reset_policy']=proof
            report['status']=OBS_ONLY
            report['requested_outputs']=report['outputs'].copy()
            report['missing_outputs']=['nav']
            warnings.append('NAV missing: validated OBS published without navigation; conversion is incomplete')
            report['outputs'].pop('nav')
            outputs.pop('nav')
        elif settings.nav:
            try:
                nav=checks['nav']=navigation(work/'output.nav')
                missing=(set(fingerprint['sfrbx_systems']) & set(settings.systems))-set(nav['records'])
                aux=[p.name for p in work.iterdir()
                     if p.name not in {'input.ubx','output.obs','output.nav'}
                     and p.is_file() and p.stat().st_size]
                if missing or aux or set(nav['records'])-set(settings.systems):
                    raise ValueError('Mixed NAV coverage uncertain. Missing systems with SFRBX: '
                                     +','.join(sorted(missing))+'; auxiliary files: '+','.join(sorted(aux)))
            except (OSError,ValueError) as error:
                report['errors'].append(str(error))
                report['status']='INCOMPLETE_NAVIGATION'
                return
        report['output_fingerprints']={key:file_fingerprint(work/('output.'+key)) for key in outputs}
        check_cancel(cancel)
        try:
            commit(work,receipt,identity(settings,report,engine),report)
        except FileExistsError as error:
            report['status']='CONFLICT'
            report['errors'].append(str(error))


def boundaries(segments, interval):
    results=[]
    segments=[segment for segment in segments if segment['status']!='SKIPPED']
    for previous,current in zip(segments,segments[1:]):
        a,b=(item['validation'].get('obs') for item in (previous,current))
        if not a or not b or not a['time_system'] or a['time_system']!=b['time_system']:
            continue
        seconds=(datetime.fromisoformat(b['first_epoch'])-datetime.fromisoformat(a['last_epoch'])).total_seconds()
        if abs(seconds-interval)>interval*.1:
            results.append(dict(before=previous['source']['path'],after=current['source']['path'],
                                seconds=seconds,time_system=a['time_system']))
    return results
