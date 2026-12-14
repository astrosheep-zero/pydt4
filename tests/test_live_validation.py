"""Offline guardrails for the committed LIVE evidence, not simulated coverage.

These tests validate the checker and artifact integrity. They never count as
real DEVONthink-command passes and never launch the application.
"""
from collections import Counter
import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from check_live_matrix import validate
import publish_live_report as publisher
from live_commands import LiveRun
from pydt4.sdef import TerminologyProfile


class LiveEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.evidence = json.loads((ROOT / 'docs/live-validation/results.json').read_text())
        cls.report = (ROOT / 'docs/live-validation/REPORT.md').read_text()

    def mutated(self):
        return copy.deepcopy(self.evidence)

    def test_complete_native_evidence_and_report(self):
        summary = validate(self.evidence, self.report)
        self.assertEqual(summary['commands'], 93)
        self.assertEqual(sum(summary['counts'].values()), 93)
        self.assertGreater(summary['commands_with_native_event'], summary['counts']['passed'])

    def test_historical_dt4_uses_its_own_suite_and_inventory(self):
        root = ROOT / 'docs/live-validation/dt4'
        data = json.loads((root / 'results.json').read_text())
        summary = validate(data, (root / 'REPORT.md').read_text())
        self.assertEqual(summary['commands'], 144)
        self.assertEqual(summary['counts'], {'passed': 105, 'defect': 4, 'not_tested': 35})
        data['metadata']['dictionary_sha256'] = {'DEVONthink.sdef': 'forged'}
        with self.assertRaisesRegex(ValueError, 'Historical DT4 dictionary mismatch'):
            validate(data)

    def test_missing_command_is_rejected(self):
        data = self.mutated()
        data['results'].pop()
        with self.assertRaisesRegex(ValueError, 'Coverage mismatch'):
            validate(data)

    def test_duplicate_command_is_rejected(self):
        data = self.mutated()
        data['results'].append(data['results'][0])
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            validate(data)

    def test_incomplete_attempt_cannot_claim_coverage(self):
        data = self.mutated()
        data['complete'] = False
        with self.assertRaisesRegex(ValueError, 'Incomplete'):
            validate(data)

    def test_pass_without_native_event_is_rejected(self):
        data = self.mutated()
        row = next(r for r in data['results'] if r['status'] == 'passed')
        row['events'] = []
        with self.assertRaisesRegex(ValueError, 'no successful native target event'):
            validate(data)

    def test_pass_without_semantic_assertion_is_rejected(self):
        data = self.mutated()
        row = next(r for r in data['results'] if r['status'] == 'passed')
        row['assertions'] = []
        with self.assertRaisesRegex(ValueError, 'semantic assertions'):
            validate(data)

    def test_harness_failure_cannot_be_reported_as_defect(self):
        data = self.mutated()
        row = next(r for r in data['results'] if r['status'] == 'defect')
        row['error'] = "AttributeError('fixture missing')"
        with self.assertRaisesRegex(ValueError, 'harness error'):
            validate(data)

    def test_exclusion_requires_concrete_evidence(self):
        data = self.mutated()
        row = next(r for r in data['results'] if r['status'] == 'not_tested')
        row['evidence'] = {}
        with self.assertRaisesRegex(ValueError, 'concrete exclusion evidence'):
            validate(data)

    def test_dirty_helper_hygiene_is_rejected(self):
        data = self.mutated()
        data['helper_cleanup']['apps_remaining'] = ['unexpected.app']
        with self.assertRaisesRegex(ValueError, 'app cleanup'):
            validate(data)

    def test_unexplained_legacy_reset_failure_is_rejected(self):
        data = self.mutated()
        data['helper_cleanup']['reset_results'][1]['stderr'] = 'unrelated error'
        with self.assertRaisesRegex(ValueError, 'Legacy identity'):
            validate(data)

    def test_stale_suite_evidence_is_rejected(self):
        data = self.mutated()
        data['metadata']['suite_sha256'] = 'not-the-source-hash'
        with self.assertRaisesRegex(ValueError, 'different live suite revision'):
            validate(data)

    def test_report_status_disagreement_is_rejected(self):
        first = next(r for r in self.evidence['results'] if r['status'] == 'passed')
        old = f"| `{first['command']}` | passed |"
        report = self.report.replace(old, f"| `{first['command']}` | defect |", 1)
        with self.assertRaisesRegex(ValueError, 'matrices disagree'):
            validate(self.evidence, report)


class FreshMatrixTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = json.loads((ROOT / 'docs/live-validation/results.json').read_text())

    def synthetic(self, target):
        data = copy.deepcopy(self.archive)
        data['metadata'].update(target=target, run_id='offline-validator-fixture',
                                database_path='/test/build/command-validation-offline/Isolated.dtBase2',
                                transport='native AEBridge, entitled ai.pydt4.live-tests helper',
                                suite_sha256=hashlib.sha256((ROOT / 'tests/live_commands.py').read_bytes()).hexdigest())
        data['helper_cleanup'] = {
            'cleaned_at': data['metadata']['finished'],
            'bundle_ids_checked': ['ai.pydt4.live-tests', 'ai.pydt.live-tests'],
            'apps_remaining': [], 'errors': [], 'reset_exit_codes': [0, 64],
            'reset_results': [
                {'bundle_id': 'ai.pydt4.live-tests', 'exit_code': 0},
                {'bundle_id': 'ai.pydt.live-tests', 'exit_code': 64,
                 'stderr': 'No such bundle identifier (OSStatus error -10814)'},
            ],
            'identity_outcomes': {'ai.pydt4.live-tests': 'revoked', 'ai.pydt.live-tests': 'unregistered_no_app_artifact'},
        }
        data['results'] = [
            {'command': key, 'status': 'passed', 'test': 'test_offline_fixture',
             'events': [{'class': spec['AppleEventClassCode'], 'id': spec['AppleEventCode'],
                         'ok': True, 'started': 'synthetic fixture', 'seconds': 0}],
             'assertions': [{'assertion': 'Offline fixture | not live evidence', 'ok': True}]}
            for key, spec in TerminologyProfile(target).commands.items()
        ]
        data['counts'] = {'passed': len(data['results'])}
        return data

    def test_fresh_profiles_render_and_validate_full_coverage(self):
        for target, size in [('dt3', 116), ('dt4', 150)]:
            with self.subTest(target=target):
                data = self.synthetic(target)
                report = publisher.render(data)
                self.assertIn(f'{size}/{size} command keys', report)
                self.assertIn(f'{size} unique dictionary keys', report)
                self.assertIn(r'Offline fixture \| not live evidence', report)
                self.assertEqual(validate(data, report)['commands'], size)

    def test_dt4_matrix_with_143_rows_is_rejected(self):
        data = self.synthetic('dt4')
        data['results'].pop()
        data['counts']['passed'] -= 1
        with self.assertRaisesRegex(ValueError, 'Coverage mismatch'):
            validate(data)

    def test_text_suite_ui_exclusion_requires_native_attempt(self):
        data = self.synthetic('dt4')
        row = next(row for row in data['results'] if row['command'] == 'boldCmd')
        row.update(status='not_tested', category='ui_permission',
                   reason='The isolated editor showed no observable change after the synthetic native event, and an interactive selection is unavailable.',
                   evidence={'before': {'bold': False}, 'after': {'bold': False}})
        data['counts'] = {'passed': 149, 'not_tested': 1}
        self.assertEqual(validate(data)['counts']['not_tested'], 1)
        row['events'] = []
        with self.assertRaisesRegex(ValueError, 'requires an attempted native target event'):
            validate(data)

    def test_dt4_cannot_use_archived_dt3_boundary(self):
        data = copy.deepcopy(self.archive)
        data['metadata']['target'] = 'dt4'
        with self.assertRaisesRegex(ValueError, 'Invalid matrix target'):
            validate(data)

    def test_default_output_distinguishes_fresh_matrices_from_archived_dt3(self):
        base = ROOT / 'docs/live-validation'
        self.assertEqual(publisher.default_output(self.archive['metadata']), base)
        for target in ('dt3', 'dt4'):
            with self.subTest(target=target):
                self.assertEqual(publisher.default_output({'run_id': 'fresh-run', 'target': target}), base / target)

    def test_publish_fresh_matrices_leave_historical_directory_untouched(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            base = root / 'docs/live-validation'
            base.mkdir(parents=True)
            archived = base / 'results.json'
            archived.write_text('preserve historical results')
            (root / 'build').mkdir()
            (root / 'build/helper-cleanup.json').write_text(json.dumps(self.synthetic('dt3')['helper_cleanup']))
            for target, size in [('dt3', 116), ('dt4', 150)]:
                with self.subTest(target=target):
                    run = root / 'build' / target
                    run.mkdir()
                    (run / 'results.json').write_text(json.dumps(self.synthetic(target)))
                    (run / 'events.jsonl').write_text('offline fixture\n')
                    with patch.object(publisher, 'ROOT', root), patch.object(sys, 'argv', ['publish_live_report.py', str(run)]), patch('builtins.print'):
                        self.assertEqual(publisher.main(), 0)
                    self.assertEqual(archived.read_text(), 'preserve historical results')
                    output = base / target
                    report = (output / 'REPORT.md').read_text()
                    self.assertIn(f'check_live_matrix.py docs/live-validation/{target}/results.json', report)
                    self.assertEqual(validate(json.loads((output / 'results.json').read_text()), report)['commands'], size)

    def test_live_schedule_and_exclusions_partition_each_profile(self):
        for target, size, excluded in [('dt3', 116, 12), ('dt4', 150, 29)]:
            with self.subTest(target=target):
                profile = TerminologyProfile(target)
                # Inspect the runner's real schedule and skip path without constructing its transport.
                run = LiveRun.__new__(LiveRun)
                run.app = SimpleNamespace(terminology=profile)
                run.commands = profile.commands
                run.meta = {'target': target}
                run.rows = {}
                run.append = lambda entry: None
                run.persist = lambda: None
                run.not_safe()
                cases = run.bootstrap_cases() + run.scheduled_cases()
                self.assertEqual(len(cases) + len(run.rows), size)
                self.assertEqual(len(run.rows), excluded)
                self.assertEqual(Counter(key for key, _ in cases) + Counter(run.rows.keys()), Counter(profile.commands.keys()))
                for key, row in run.rows.items():
                    self.assertGreaterEqual(len(row['reason']), 90, key)
                    self.assertTrue(row['evidence']['terminology'], key)
                    self.assertIn(row['category'], {'modal', 'safety'})


if __name__ == '__main__':
    unittest.main()
