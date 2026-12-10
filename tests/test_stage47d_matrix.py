"""Pure matrix builder contract; no native converter or scientific inputs."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from stage47d_matrix import build_cases


class MatrixPreparationTests(unittest.TestCase):
    def arguments(self):
        return ['convbin.exe', '-r', 'ubx', '-v', '3.02', '-f', '4', '-mask',
                'CL2I,CL6I,CL7I,GL1C,RL1C,EL1C', '-y', 'J', '-y', 'S', '-y', 'I',
                '-o', 'output.obs', '-od', '-os', '-hr', 'UNKNOWN/ZED-X20P/UNKNOWN',
                '-n', 'output.nav', 'input.ubx']

    def test_exactly_one_factor_and_independent_copies(self):
        baseline = self.arguments()
        before = deepcopy(baseline)
        cases = build_cases(baseline)
        self.assertEqual(baseline, before)
        self.assertEqual(len(cases), 7)
        self.assertEqual(cases[-1]['status'], 'BLOCKED')
        self.assertIsNone(cases[-1]['arguments'])
        for case in cases[:-1]:
            with self.subTest(case=case['case_id']):
                self.assertEqual(case['status'], 'PREPARED_NOT_EXECUTED')
                if case['factor'] is None:
                    self.assertEqual(case['arguments'], before)
                    continue
                changed = case['arguments'].copy()
                flag = {'mask': '-mask', 'frequency_count': '-f',
                        'rinex_version': '-v'}[case['factor']]
                expected = before.copy()
                position = expected.index(flag)
                del expected[position:position + 2]
                if flag in changed:
                    position = changed.index(flag)
                    del changed[position:position + 2]
                self.assertEqual(changed, expected)
        cases[0]['arguments'][0] = 'changed'
        self.assertEqual(baseline, before)
        self.assertEqual(cases[1]['arguments'][0], before[0])

    def test_c6i_mask_preserves_control_systems(self):
        cases = {case['case_id']: case for case in build_cases(self.arguments())}
        arguments = cases['mask_c6i_only']['arguments']
        self.assertEqual(arguments[arguments.index('-mask') + 1], 'CL6I,GL1C,RL1C,EL1C')

    def test_unexpected_baseline_is_rejected(self):
        for flag, value in (('-r', 'rinex'), ('-v', '3.04'), ('-f', '5'),
                            ('-o', '../output.obs'), ('-n', 'C:/outside.nav')):
            with self.subTest(flag=flag):
                arguments = self.arguments()
                arguments[arguments.index(flag) + 1] = value
                with self.assertRaises(ValueError):
                    build_cases(arguments)
        for arguments in ([], None, ['convbin.exe', '\x00']):
            with self.assertRaises(ValueError):
                build_cases(arguments)
