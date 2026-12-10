from pathlib import Path
import tempfile
import unittest
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from stage47d_evidence import parse_obs, excerpt, validate_arguments
from stage47d_followup import trace_signal_counts

def header(text,label):
    return text.ljust(60)+label

def sample(version='3.04'):
    return '\n'.join([header(version.rjust(9)+' '*11+'OBSERVATION DATA    M: Mixed','RINEX VERSION / TYPE'),header('G    4 C1C L1C D1C S1C','SYS / # / OBS TYPES'),header(' '*48+'GPS','TIME OF FIRST OBS'),header('','END OF HEADER'),'> 2026 12 02 00 00 19.0000000  0  1','G01'+f'{123.0:14.3f}  '+f'{456.0:14.3f}12'+f'{float("nan"):14}  '+' '*16])+'\n'

class EvidenceTests(unittest.TestCase):
    def test_trace_counts_are_occurrences(self):
        result=trace_signal_counts('2 ubx rxmrawx signal error: sat=126 sigid=4\n'*2+'2 ubx rxmrawx signal error: sat=138 sigid=5\n')
        self.assertEqual(result['signal_error_counts_by_sigid'],{'4':2,'5':1,'7':0})
        self.assertEqual(result['signal_error_counts_by_sat_sigid']['126:4'],2)

    def parse(self,text):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'a.obs'; p.write_text(text)
            return parse_obs(p)

    def test_numeric_fields_lli_ssi_and_nonfinite(self):
        for version in ('3.02','3.04'):
            text=sample(version)
            result=self.parse(text)
            self.assertEqual(result['finite_fields'],{'G:C1C':1,'G:L1C':1})
            self.assertEqual(result['nonfinite_fields'],{'G:D1C':1})
            self.assertEqual(result['blank_fields'],{'G:S1C':1})
            old=result['numeric_lli_ssi_sha256']['G']
            for replacement in ('456.00022','456.00013'):
                self.assertNotEqual(old,self.parse(text.replace('456.00012',replacement))['numeric_lli_ssi_sha256']['G'])

    def test_header_kind_end_and_time_scale(self):
        for text in (sample().replace('OBSERVATION DATA','NAVIGATION DATA '),sample().replace('END OF HEADER','NO HEADER END'),sample().replace('GPS','UTC')):
            with self.assertRaises(ValueError):
                self.parse(text)

    def test_exact_epoch_precision_and_order(self):
        text=sample()
        for changed in (text.replace('19.0000000','19.000000'),text+text.split('END OF HEADER\n')[1]):
            with self.assertRaises(ValueError):
                self.parse(changed)
        changed=text+text.split('END OF HEADER\n')[1].replace('19.0000000','19.0000001')
        self.assertEqual(len(self.parse(changed)['epochs']),2)

    def test_truncated_record_and_field(self):
        text=sample()
        for changed in (text.rsplit('\n',2)[0]+'\n',text[:-5]+'\n'):
            with self.assertRaisesRegex(ValueError,'Truncated'):
                self.parse(changed)

    def test_continuation(self):
        text=sample(); row=text.splitlines()[-1]
        text=text.replace(row,row[:35]+'\n   '+row[35:])
        self.assertEqual(self.parse(text)['finite_fields'],{'G:C1C':1,'G:L1C':1})

    def test_path_guards(self):
        args=['-r','ubx','-v','3.04','-f','4','-o','output.obs','-n','output.nav','input.ubx']
        validate_arguments(args)
        validate_arguments(['-trace','2']+args,trace=True)
        for bad in (['-d','C:/outside']+args,args[:-1]+['extra.ubx','input.ubx'],args[:-1]+['-o','x.obs','input.ubx'],[a.replace('output.obs','../outside.obs') for a in args],['-trace','2']+args):
            with self.assertRaises(ValueError):
                validate_arguments(bad)

    def test_bad_checksum_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'in.ubx'; p.write_bytes(b'\xb5\x62\x01\x01\x00\x00\x00\x00')
            with self.assertRaisesRegex(ValueError,'Checksum'):
                excerpt(p,Path(d)/'out.ubx')
