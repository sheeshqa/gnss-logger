"""Explicit alternate-release research; only executable differs from saved anchors."""
from pathlib import Path
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import shutil
import subprocess
import time
import stage47d_evidence as e

OLD=e.OUT
FOLLOW=e.ROOT/'reports/stage47d-followup-20261204-01'
PROVENANCE=e.ROOT/'reports/stage47d-converter-20261204-01'
OUT=e.ROOT/'reports/stage47d-alternate-20261210-01'
ALTERNATE=PROVENANCE/'convbin.exe'
EXPECTED=dict(bytes=1361920,sha256='245647b373cdc95f369dac2187027b36fe7dd0e035c57e2d48582bfb72f75d0b')

def observation_records(path):
    analysis=e.parse_obs(path)
    lines=Path(path).read_text(encoding='ascii').splitlines()
    i=next(i for i,line in enumerate(lines) if line[60:80].strip()=='END OF HEADER')+1
    records={}; clocks=[]
    while i<len(lines):
        parts=lines[i][1:].split(); i+=1
        epoch=' '.join(parts[:6]); flag=int(parts[6]); n=int(parts[7])
        clocks.append([epoch,flag,parts[8:] or None])
        for _ in range(n):
            line=lines[i]; i+=1
            sv=line[:3]; body=line[3:]; codes=analysis['codes'][sv[0]]
            while len(body)<16*len(codes) and i<len(lines) and lines[i].startswith('   '):
                body=body.ljust(((len(body)+15)//16)*16)+lines[i][3:]; i+=1
            for j,code in enumerate(codes):
                field=body[j*16:(j+1)*16]; value=field[:14].strip()
                number=str(Decimal(value.replace('D','E')).normalize()) if value else None
                records[(epoch,sv,code)]=(number,field[14:16])
    return analysis,records,clocks

def compare_paths(old,new):
    a,ra,ca=observation_records(old); b,rb,cb=observation_records(new)
    systems={}
    for system in 'GRE':
        common=set(a['codes'].get(system,[]))&set(b['codes'].get(system,[]))
        left={k:v for k,v in ra.items() if k[1][0]==system and k[2] in common}
        right={k:v for k,v in rb.items() if k[1][0]==system and k[2] in common}
        diffs=[dict(key=k,old=left.get(k),alternate=right.get(k)) for k in sorted(left.keys()|right.keys()) if left.get(k)!=right.get(k)]
        def digest(rows):
            return hashlib.sha256(json.dumps(sorted(rows.items()),separators=(',',':')).encode()).hexdigest()
        systems[system]=dict(common_codes=sorted(common),common_values_lli_ssi_equal=left==right,
            old_common_hash=digest(left),alternate_common_hash=digest(right),
            differing_fields=len(diffs),bounded_differences=diffs[:20],
            added_codes=sorted(set(b['codes'].get(system,[]))-set(a['codes'].get(system,[]))),
            removed_codes=sorted(set(a['codes'].get(system,[]))-set(b['codes'].get(system,[]))),
            added_code_finite_counts={k:v for k,v in b['finite_fields'].items() if k.startswith(system+':') and k[2:] not in a['codes'].get(system,[])})
    return dict(anchor=str(old),anchor_fingerprint=e.fingerprint(old),alternate=str(new),alternate_fingerprint=e.fingerprint(new),
        gps_epochs_equal=a['epochs']==b['epochs'],clock_fields_and_epoch_flags_equal=ca==cb,
        old_clock_fields=ca,alternate_clock_fields=cb,gre=systems,
        old_beidou={k:v for k,v in a['finite_fields'].items() if k.startswith('C:')},
        alternate_beidou={k:v for k,v in b['finite_fields'].items() if k.startswith('C:')},
        requested_counts={code:{kind:b['finite_fields'].get('C:'+kind+code,0) for kind in 'CLDS'} for code in ('6I','1X','5X')})

def launch(executable,expected,args,folder,help_only=False,cancel=None,clip=None):
    if e.fingerprint(executable)!=expected:
        raise ValueError('Executable fingerprint mismatch')
    if not folder.resolve().is_relative_to(OUT.resolve()) or folder.resolve()==OUT.resolve():
        raise ValueError('Outside isolated output')
    if help_only:
        if args!=['-?']:
            raise ValueError('Unexpected help argv')
    else:
        e.validate_arguments(args)
        if clip is None or not Path(clip).is_file():
            raise ValueError('Conversion requires a saved input clip')
    original_input=e.fingerprint(clip) if clip is not None else None
    folder.mkdir(parents=True,exist_ok=False)
    if clip is not None:
        with Path(clip).open('rb') as source,(folder/'input.ubx').open('xb') as target:
            shutil.copyfileobj(source,target)
        if e.fingerprint(folder/'input.ubx')!=original_input:
            raise ValueError('Staged input fingerprint mismatch')
    result=dict(argv=[str(executable)]+args,converter=expected,cwd=str(folder),
        started_utc=datetime.now(timezone.utc).isoformat(),timed_out=False,cancelled=False,
        size_limit_exceeded=False,size_limit_bytes=8*1024*1024)
    with (folder/'stdout.bin').open('xb') as stdout,(folder/'stderr.bin').open('xb') as stderr:
        child=subprocess.Popen(result['argv'],cwd=folder,shell=False,stdout=stdout,stderr=stderr)
        result['pid']=child.pid
        try:
            deadline=time.monotonic()+120
            while child.poll() is None:
                if cancel is not None and cancel.is_set():
                    result['cancelled']=True; child.kill(); break
                if sum(p.stat().st_size for p in folder.iterdir() if p.is_file() and p.name!='input.ubx')>result['size_limit_bytes']:
                    result['size_limit_exceeded']=True; child.kill(); break
                if time.monotonic()>deadline:
                    result['timed_out']=True; child.kill(); break
                time.sleep(.02)
        except BaseException:
            result['cancelled']=True
            if child.poll() is None:
                child.kill()
            raise
        finally:
            result['returncode']=child.wait()
            result['reaped']=child.returncode is not None
            result['finished_utc']=datetime.now(timezone.utc).isoformat()
            result['converter_unchanged']=e.fingerprint(executable)==expected
            result['input_unchanged']=(clip is None or (
                e.fingerprint(clip)==original_input and
                e.fingerprint(folder/'input.ubx')==original_input))
            result['input_fingerprint']=original_input
            e.write(folder/'process.json',result)
    if result['timed_out'] or result['cancelled'] or result['size_limit_exceeded'] or not result['converter_unchanged'] or not result['input_unchanged'] or (result['returncode'] and not help_only):
        raise ValueError('Native launch failed '+str(folder))
    return result

def main():
    OUT.mkdir(exist_ok=False)
    protected=e.load(OLD/'inventory-after.json')
    if len(protected)!=93:
        raise ValueError('Expected protected93')
    def research_inventory():
        return {str(p):e.fingerprint(p) for root in (OLD,FOLLOW,PROVENANCE) for p in root.rglob('*') if p.is_file()}
    def inventory():
        return {p:e.fingerprint(p) for p in protected}
    before=inventory(); research=research_inventory()
    e.write(OUT/'inventory-before.json',before)
    e.write(OUT/'research-before.json',research)
    provenance=e.load(PROVENANCE/'provenance.json')
    result=dict(schema='stage47d.alternate.v1',provenance=provenance,errors=[],receivers={},
        comparison_factor='Executable only for every anchor; not a production fix')
    try:
        if before!=protected or e.fingerprint(e.EXE)['sha256']!=e.SHA or e.fingerprint(ALTERNATE)!=EXPECTED:
            raise ValueError('Protected inputs or alternate hash mismatch')
        if provenance['executable_sha256']!=EXPECTED['sha256'] or provenance['executable_bytes']!=EXPECTED['bytes']:
            raise ValueError('Provenance executable mismatch')
        help_result=launch(ALTERNATE,EXPECTED,['-?'],OUT/'help',help_only=True)
        help_text=(OUT/'help/stderr.bin').read_text(encoding='ascii',errors='replace')+(OUT/'help/stdout.bin').read_text(encoding='ascii',errors='replace')
        e.write(OUT/'help-analysis.json',dict(process=help_result,bounded_version_lines=[line for line in help_text.splitlines() if 'convbin' in line.lower() or 'rtklib' in line.lower()][:12],
            limitation='Release tag from publisher provenance; help may not identify exact build'))
        for receiver in ('X20P','F9P'):
            setup=e.load(OLD/receiver/'saved-setup.json')
            cases={c['case_id']:c for c in setup['cases']}
            clip=OLD/receiver/'excerpt.ubx'
            proof=e.load(OLD/receiver/'excerpt-provenance.json')
            if e.fingerprint(clip)!=proof['excerpt']:
                raise ValueError('Exact clip mismatch')
            result['receivers'][receiver]={}
            anchors=[('baseline',OLD/receiver/'baseline'),('mask_none_304',FOLLOW/receiver/'mask_none_304'),('rinex_304',OLD/receiver/'rinex_304')]
            for name,anchor in anchors:
                saved=e.load(anchor/'process.json')
                args=saved['argv'][1:]
                if saved['argv'][0]!=str(e.EXE) or saved['converter']['sha256']!=e.SHA:
                    raise ValueError('Unexpected saved converter')
                folder=OUT/receiver/name
                e.validate_arguments(args)
                process=run_conversion(args,folder,clip)
                obs=e.parse_obs(folder/'output.obs')
                e.write(folder/'obs-analysis.json',obs)
                comparison=compare_paths(anchor/'output.obs',folder/'output.obs')
                e.write(folder/'comparison.json',comparison)
                nav=folder/'output.nav'
                nav_counts=Counter(line[0] for line in nav.read_text(encoding='ascii').splitlines() if len(line)>3 and line[0] in 'GRECJSI' and line[1:3].isdigit()) if nav.exists() else Counter()
                e.write(folder/'nav-analysis.json',dict(records=dict(nav_counts),fingerprint=e.fingerprint(nav) if nav.exists() else None,limitation='Short clip may have incomplete ephemerides'))
                result['receivers'][receiver][name]=dict(requested_counts=comparison['requested_counts'],
                    alternate_beidou=comparison['alternate_beidou'],gps_epochs_equal=comparison['gps_epochs_equal'],
                    clock_fields_and_epoch_flags_equal=comparison['clock_fields_and_epoch_flags_equal'],
                    gre={s:{k:v for k,v in row.items() if k not in ('bounded_differences',)} for s,row in comparison['gre'].items()},process=process)
                print(receiver,name,result['receivers'][receiver][name]['alternate_beidou'],flush=True)
    except BaseException as exc:
        result['errors'].append(repr(exc)); raise
    finally:
        after=inventory(); research_after=research_inventory()
        e.write(OUT/'inventory-after.json',after)
        e.write(OUT/'research-after.json',research_after)
        result.update(protected93_unchanged=before==after,prior_research_unchanged=research==research_after)
        owned=[Path(__file__),Path(e.__file__),Path(__file__).with_name('stage47d_followup.py'),Path(__file__).parents[1]/'tests/test_stage47d_evidence.py']
        result['owned_source_fingerprints']={str(p):e.fingerprint(p) for p in owned}
        e.write(OUT/'summary.json',result)


def run_conversion(args,folder,clip):
    return launch(ALTERNATE,EXPECTED,args,folder,clip=clip)

if __name__=='__main__':
    main()
