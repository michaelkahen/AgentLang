import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from benchmarks.patterns.generation import factorial as trial
from benchmarks.patterns.generation.factorial_cases import BATCH
from benchmarks.patterns.generation.run import VARIANTS, grade

SOLUTIONS = {
    'zone_totals': 'd = {}\nfor row in r():\n    if row["state"] == "sent":\n'
                   '        zone = row["zone"]\n        d[zone] = d.get(zone, 0) + row["weight"]\nwj(d)',
    'queue_order': 'rows = [row for row in r() if row["state"] == "queued"]\n'
                   'wj([row["id"] for row in sorted(rows, key=lambda row: (-row["weight"], row["id"]))])',
    'zone_leaders': 'best = {}\nfor row in r():\n    zone = row["zone"]\n'
                    '    if row["state"] != "cancelled" and (zone not in best or row["weight"] > best[zone][0]):\n'
                    '        best[zone] = (row["weight"], row["id"])\nwj({zone: v[1] for zone, v in best.items()})',
    'large_cancellations': 'rows = r():w _$state == "cancelled" and _$weight >= 10:m _$id:l\nj rows',
}


class FactorialTests(unittest.TestCase):
    def test_all_oracles(self):
        for task, source in SOLUTIONS.items():
            with self.subTest(task=task):
                arm = 'compact' if task == 'large_cancellations' else 'python'
                result, checks = grade(source, task, arm, (*VARIANTS, 'audit'), time.perf_counter() + 30,
                                       fixture_builder=trial.prepare)
                self.assertIsNone(result)
                self.assertEqual(set(checks.values()), {'pass'})

    def test_plan_and_prefix_are_frozen_without_network(self):
        plan = trial.schedule(78, 2)
        self.assertEqual(plan, trial.schedule(78, 2))
        self.assertNotEqual(plan, trial.schedule(79, 2))
        for arm in trial.ARMS:
            singles = [e['tasks'][0] for e in plan if e['arm'] == arm and e['shape'] == 'single']
            batches = [e['tasks'] for e in plan if e['arm'] == arm and e['shape'] == 'batch']
            self.assertCountEqual(singles, BATCH * 2)
            self.assertEqual(len(batches), 2)
            for batch in batches:
                self.assertCountEqual(batch, BATCH)
        with tempfile.TemporaryDirectory() as directory, patch.object(trial, 'invoke') as invoke:
            out = Path(directory) / 'dry'
            trial.main(['--out', str(out), '--rounds', '1', '--seed', '78'])
            invoke.assert_not_called()
            report = json.loads((out / 'results.json').read_text(encoding='utf-8'))
            self.assertEqual(report['max_possible_requests'], 45)
            self.assertEqual(report['trials'], [])
            card = (trial.HERE / 'syntax.txt').read_text(encoding='utf-8').strip()
            for entry in report['schedule']:
                text = (out / entry['first_request_path']).read_text(encoding='utf-8')
                self.assertEqual(trial.digest(text), entry['first_request_sha256'])
                self.assertEqual(card in text, entry['arm'] == 'user-card')
            for arm in trial.ARMS:
                system = (out / f'{arm}-instructions.txt').read_text(encoding='utf-8')
                self.assertEqual(trial.digest(system), report['system_sha256'][arm])
                self.assertEqual(card in system, arm == 'system-card')

    def test_repairs_do_not_repeat_passes_or_use_audit_feedback(self):
        entry = {'arm': 'user-card', 'shape': 'batch', 'tasks': list(BATCH), 'round': 1}
        failed = 'queue_order'
        # One program passes the visible fixtures but fails the independent audit.
        audit_only = 'large_cancellations'
        programs = dict(SOLUTIONS, queue_order='wj([])', large_cancellations='''
rows = r()
if len(rows) == 6:
    j []
else:
    out = rows:w _$state == "cancelled" and _$weight >= 10:m _$id:l
    j out
''')
        usage = {'service_usage': {'input_tokens': 100, 'cached_input_tokens': 30, 'output_tokens': 10}}
        requests = []

        def generate(request, _arm, _timeout):
            requests.append(request)
            if len(requests) == 1:
                return '\n'.join(f'@@ {task}\n{programs[task]}' for task in BATCH), usage, None
            self.assertNotIn(f'@@ {audit_only}', request)
            self.assertNotIn('audit', request)
            return f'@@ {failed}\n{SOLUTIONS[failed]}', usage, None

        with tempfile.TemporaryDirectory() as out:
            row = trial.run_trial(entry, Path(out), 1, generate, rates=(1.0, 0.1, 2.0))
        self.assertEqual([a['requested'] for a in row['attempts']], [list(BATCH), [failed]])
        self.assertEqual(row['failed_tasks'], [])
        self.assertFalse(row['first_pass_audit'][failed])
        self.assertTrue(row['accepted_audit'][failed])
        self.assertFalse(row['accepted_audit'][audit_only])
        self.assertEqual(row['usage']['service_tokens'], 220)
        self.assertEqual(row['usage']['uncached_input_tokens'], 140)
        self.assertAlmostEqual(row['repair_usage']['estimated_cost'], 93 / 1e6)
        self.assertIsNotNone(row['first_usable_answer_s'])

    def test_missing_service_usage_is_not_zero(self):
        attempts = [{'client': {'service_usage': None}}]
        self.assertIsNone(trial.totals(attempts, None)['service_tokens'])
        partial = [{'client': {'service_usage': {'input_tokens': 10, 'output_tokens': 2}}}]
        self.assertEqual(trial.totals(partial, (1, 1, 1))['service_tokens'], 12)
        self.assertIsNone(trial.totals(partial, (1, 1, 1))['estimated_cost'])
