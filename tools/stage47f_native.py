"""Isolated native cancellation evidence; never changes production behavior."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
ROOT = PROJECT.parents[1]
sys.path.insert(0, str(PROJECT))
from gnss_logger.conversion import engine
from gnss_logger.conversion.config import load
from gnss_logger.conversion.selection import file_source

OUT = ROOT / 'reports/stage47f-native-20261210-04'
PRIOR = ROOT / 'reports/stage47d-native-20261204-01'


def fp(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda: f.read(1048576), b''):
            h.update(b)
    return dict(bytes=path.stat().st_size, sha256=h.hexdigest())


def write(path, value):
    with path.open('x', encoding='utf-8') as f:
        json.dump(value, f, indent=2, default=str)


class Observer:
    """Returns untouched real Popen objects; records only, never delays children."""
    def __init__(self):
        self.real = subprocess.Popen
        self.children = []

    def __call__(self, *args, **kwargs):
        p = self.real(*args, **kwargs)
        self.children.append((p, kwargs, dict(pid=p.pid, args=args[0],
            spawn_monotonic=time.monotonic(), spawn_utc=utc_now(), cwd=str(kwargs.get('cwd')))))
        return p

    def cleanup(self):
        for p, _, row in self.children:
            if p.poll() is None:
                row['emergency_cleanup'] = True
                p.kill()
            row['confirmed_wait_returncode'] = p.wait(timeout=5)
            row['cleanup_poll'] = p.poll()
            row['confirmed_wait_utc'] = utc_now()


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def assertions(cases, unchanged):
    cancels = [r for r in cases if r['kind'] == 'cancel']
    timeouts = [r for r in cases if r['kind'] == 'timeout']
    checks = dict(
        cases_exactly_8=len(cases) == 8,
        cancels_exactly_6=len(cancels) == 6,
        timeouts_exactly_2=len(timeouts) == 2,
        per_receiver_counts=all(sum(r['receiver'] == receiver for r in cancels) == 3
                                and sum(r['receiver'] == receiver for r in timeouts) == 1
                                for receiver in ('F9P', 'X20P')),
        cancellation_evidence=all(r.get('poll_before_cancel', 'missing') is None
            and (r.get('obs_bytes_before_cancel', 0) > 4096 or r.get('stderr_bytes', 0) > 1024)
            and r.get('progress_reason') in ('obs_bytes_gt_4096', 'stderr_bytes_gt_1024')
            and r.get('stderr_bytes', 0) > 0 and r.get('pid')
            and 0 <= r.get('cancel_to_confirmed_wait_s', 99) <= 5
            and r.get('within_5s') is True
            and r.get('result', {}).get('exception') == 'KeyboardInterrupt: Conversion cancelled'
            for r in cancels),
        timeout_evidence=all(r.get('result', {}).get('value', {}).get('timed_out') is True
                             for r in timeouts),
        all_processes_reaped=all(len(r.get('children', [])) == 1
            and not r.get('thread_alive', True)
            and all(c.get('cleanup_poll') is not None
                    and c.get('confirmed_wait_returncode') == c.get('cleanup_poll')
                    and not c.get('emergency_cleanup', False) for c in r['children']) for r in cases),
        no_output_cap_triggered=all(not r.get('output_cap_triggered', False) for r in cases),
        fingerprints_unchanged=unchanged)
    return checks


def bounded_main():
    global OUT
    import shutil
    OUT = ROOT/'reports/stage47f-native-20261210-04'
    OUT.mkdir(exist_ok=False)
    settings = load(PROJECT/'config/config.toml')
    provenance = {r:json.loads((PRIOR/r/'excerpt-provenance.json').read_text()) for r in ('F9P','X20P')}
    paths = [p for p in (PROJECT/'gnss_logger').rglob('*') if p.is_file() and '__pycache__' not in p.parts]
    paths += [p for p in (PROJECT/'config').rglob('*') if p.is_file()]
    paths += [Path(__file__), settings.executable, PRIOR/'inventory-before.json', PRIOR/'inventory-after.json']
    paths += [Path(v['source']) for v in provenance.values()]
    paths += [PRIOR/r/'excerpt-provenance.json' for r in provenance]
    before = {str(p):fp(p) for p in paths}
    write(OUT/'fingerprints-before.json',before)
    write(OUT/'provenance.json',provenance)
    write(OUT/'runner.json',dict(pid=os.getpid(),started_utc=utc_now(),free_bytes=shutil.disk_usage(ROOT).free,
          prior_runner_pids=[2240,2096],prior_status='stopped; owned interrupted snapshot removed'))
    cases=[]
    try:
        for receiver, prov in provenance.items():
            source=Path(prov['source'])
            assert fp(source)==prov['source_fingerprint']
            for n in range(4):
                free=shutil.disk_usage(ROOT).free
                if free < 150*1024*1024:
                    raise RuntimeError('Free space below 150MiB safety floor')
                folder=OUT/f'{receiver}-{n}'
                folder.mkdir()
                cancel=threading.Event()
                observer=Observer()
                row=dict(receiver=receiver,kind='timeout' if n==3 else 'cancel',free_before=free, started_utc=utc_now())
                args=engine.command(settings,file_source(source),{'-hr'})
                args[-1]=str(source)
                result={}
                def worker():
                    try:
                        result['value']=engine.invoke(args,folder,.1 if n==3 else 10,cancel=cancel)
                    except BaseException as e:
                        result['exception']=type(e).__name__+': '+str(e)
                t=threading.Thread(target=worker)
                start=time.monotonic()
                try:
                    with patch.object(engine.subprocess,'Popen',observer):
                        t.start()
                        deadline=start+5
                        while t.is_alive() and time.monotonic()<deadline:
                            if observer.children:
                                p,kw,child=observer.children[0]
                                if kw['stderr'].closed:
                                    break
                                try:
                                    size=os.fstat(kw['stderr'].fileno()).st_size
                                except (OSError, ValueError):
                                    # invoke may close its temporary log after child exit.
                                    row['log_handle_closed_during_observation']=True
                                    break
                                obs_path=folder/'output.obs'
                                obs_bytes=obs_path.stat().st_size if obs_path.exists() else 0
                                output_bytes=sum(f.stat().st_size for f in folder.iterdir() if f.is_file())
                                if output_bytes>8*1024*1024:
                                    row['output_cap_triggered']=True
                                    cancel.set()
                                if n!=3 and (obs_bytes>4096 or size>1024) and p.poll() is None:
                                    row.update(pid=p.pid,stderr_bytes=size,poll_before_cancel=p.poll(),
                                               obs_bytes_before_cancel=obs_bytes,
                                               progress_reason='obs_bytes_gt_4096' if obs_bytes>4096 else 'stderr_bytes_gt_1024',
                                               cancel_monotonic=time.monotonic(), cancel_utc=utc_now())
                                    if row['poll_before_cancel'] is None:
                                        cancel.set()
                                        row['wait_returncode']=p.wait(timeout=5)
                                        row['reap_monotonic']=time.monotonic()
                                        row['reap_utc']=utc_now()
                                        row['cancel_to_confirmed_wait_s']=row['reap_monotonic']-row['cancel_monotonic']
                                        row['within_5s']=row['cancel_to_confirmed_wait_s']<=5
                                        break
                            time.sleep(.001)
                        if n!=3 and 'cancel_monotonic' not in row:
                            row['limitation']='No live child meeting processing threshold observed; not a passing cancellation case'
                            cancel.set()
                        t.join(timeout=12)
                finally:
                    cancel.set()
                    observer.cleanup()
                    t.join(timeout=5)
                    row.update(ended_utc=utc_now(),total_s=time.monotonic()-start,result=result,
                               children=[r for _,_,r in observer.children],thread_alive=t.is_alive())
                    row['outputs']={str(f):fp(f) for f in folder.iterdir() if f.is_file()}
                    # Delete only exact converter-created outputs from this exclusive case directory.
                    for f in list(folder.iterdir()):
                        if f.is_file():
                            f.unlink()
                    write(folder/'evidence.json',row)
                    cases.append(row)
    finally:
        after={str(p):fp(p) for p in paths}
        write(OUT/'fingerprints-after.json',after)
        checks=assertions(cases,before==after)
        write(OUT/'summary.json',dict(passed=all(checks.values()),assertions=checks,
              all_processes_reaped=checks['all_processes_reaped'], ended_utc=utc_now(),
              scope='Actual engine.invoke only; full ConversionJob pipeline not established.',
              fingerprints_unchanged=before==after,cases=cases,
              limitations=['Direct actual engine.invoke on original saved long UBX; no snapshot.',
              'No revised ConversionJob or committed-output preservation test; disk constraint.',
              'Processing threshold: OBS bytes >4096 or stderr bytes >1024; not parsed epoch progress. Current host only.',
              '8MiB sampled output cap and 10s invoke deadline; no user data deleted.']))
    print(OUT,flush=True)


if __name__ == '__main__':
    bounded_main()
