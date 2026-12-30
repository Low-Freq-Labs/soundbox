"""Adversarial evidence checks for the local/CI validation boundary."""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
import xml.etree.ElementTree as ET

from scripts import validation, validation_inputs
from scripts.validation_sensitivity import FAULTS, check_detection, mutated_source


class ActualExecutionEvidence(unittest.TestCase):
    def test_wrong_patch_refused_before_release_work_or_receipt_changes(self):
        with tempfile.TemporaryDirectory() as area:
            directory = Path(area) / 'check'
            receipt = directory / 'release.json'
            with mock.patch.object(validation, 'DIRECTORY', directory), \
                    mock.patch.object(validation, 'RECEIPT', receipt), \
                    mock.patch.object(sys, 'version_info', (3, 14, 4)), \
                    mock.patch.object(sys, 'version', '3.14.4 (test)'), \
                    mock.patch.object(validation, 'default_workers', side_effect=AssertionError), \
                    mock.patch.object(validation.inputs, 'capture', side_effect=AssertionError):
                for flags in (['--render'], ['--verify']):
                    with self.subTest(flags=flags), mock.patch.object(sys, 'argv', ['validation', *flags]):
                        with self.assertRaisesRegex(SystemExit, r'3\.14\.10.*3\.14\.4.*[.]venv.*requirements'):
                            validation.main()
                        self.assertFalse(directory.exists())
                directory.mkdir()
                receipt.write_bytes(b'preserved')
                for action in (validation.verify_current, lambda: validation.release(SimpleNamespace(workers=1))):
                    with self.assertRaisesRegex(SystemExit, 'Release requires Python'):
                        action()
                    self.assertEqual(receipt.read_bytes(), b'preserved')


    def test_renderer_child_has_private_profile_paths(self):
        from scripts import check_tests
        from soundbox import cdj_usb

        with tempfile.TemporaryDirectory() as area:
            home = Path(area) / 'renderer'
            probe = Path(area) / 'probe.py'
            probe.write_text("import json, os\nprint(json.dumps([os.environ[k] for k in "
                             "('HOME', 'CFFIXED_USER_HOME', 'XDG_CONFIG_HOME', 'SOUNDBOX_CDJ_REFERENCE')]))")
            with (mock.patch.dict(os.environ, HOME=area, SOUNDBOX_CDJ_REFERENCE=area),
                  mock.patch.object(cdj_usb, 'renderer_path', return_value=Path(sys.executable)),
                  mock.patch.object(cdj_usb, 'subprocess', check_tests._renderer_processes(home))):
                self.assertEqual(cdj_usb.run_renderer(str(probe), area),
                                 [str(home), str(home), str(home / '.config'), area])
                self.assertEqual(os.environ['HOME'], area)

    def test_worker_identifies_failed_subtest_before_suite_finishes(self):
        import io
        from scripts import check_tests
        stream = io.StringIO()
        class Probe(unittest.TestCase):
            def runTest(self):
                with self.subTest(gesture='left'):
                    self.fail('wrong grid')
        case = Probe()
        result = unittest.TextTestRunner(stream=stream, resultclass=check_tests.TimedResult)._makeResult()
        with mock.patch.dict(check_tests._ERROR_STATE):
            case.run(result)
        self.assertFalse(result.wasSuccessful())
        self.assertIn(case.id(), stream.getvalue())
        self.assertIn("gesture='left'", stream.getvalue())
        self.assertIn('wrong grid', stream.getvalue())

    def report(self):
        ids = ['test_example.Case.test_one', 'test_example.Case.test_two']
        return dict(scope='full', phase='offscreen', platform='offscreen', run_id='current',
                    passed=True, selected=ids, inventory=ids, executed=list(ids), ran=2,
                    skipped=0, expected_failures=0, errors=[], failures=[],
                    unhandled_errors=[],
                    case_timings=[dict(id=identity, seconds=.1) for identity in ids])

    def test_verification_checks_the_report_bound_to_the_receipt(self):
        with tempfile.TemporaryDirectory() as area:
            directory = Path(area)
            receipt = directory / 'release.json'
            phase = directory / 'offscreen.json'
            stale = dict(self.report(), run_id='old')
            phase.write_text(json.dumps(stale))
            (directory / 'native.json').write_text('{}')
            snapshot = dict(repository={}, environment={})
            receipt.write_text(json.dumps(dict(
                status='passed', version=1, render=True, run_id='current',
                inputs=snapshot, artifacts={}, fixtures={},
                report_digests={'offscreen': validation_inputs.digest(stale), 'native': 'invalid'})))
            digest = validation_inputs.digest

            def replace_after_digest(report):
                result = digest(report)
                phase.write_text(json.dumps(self.report()))
                return result

            with mock.patch.object(validation, 'DIRECTORY', directory), \
                    mock.patch.object(validation, 'RECEIPT', receipt), \
                    mock.patch.object(validation, 'artifact_inputs', return_value={}), \
                    mock.patch.object(validation_inputs, 'capture', return_value=snapshot), \
                    mock.patch.object(validation_inputs, 'fixture_inputs', return_value={}):
                with mock.patch.object(validation_inputs, 'digest', side_effect=replace_after_digest):
                    with self.assertRaisesRegex(ValueError, 'stale or failed actual execution: offscreen'):
                        validation.verify_current()
                with self.assertRaisesRegex(ValueError, 'Test report changed: offscreen'):
                    validation.verify_current()

    def test_saved_summary_cannot_overstate_execution_or_lose_required_journeys(self):
        reports = [self.report()]
        rows = [dict(name='journey', selectors={'test_example': reports[0]['executed']})]
        with mock.patch.object(validation, 'verify', return_value=2), \
                mock.patch.object(validation, 'coverage_results', return_value=rows):
            validation.verify_summary(dict(tests=2, coverage=deepcopy(rows)), reports)
            for record in (dict(tests=3, coverage=rows), dict(tests=2, coverage=[]), dict(tests=2)):
                with self.subTest(record=record), self.assertRaisesRegex(ValueError, 'executed cases'):
                    validation.verify_summary(record, reports)

    def test_planned_counts_cannot_conceal_unexecuted_repeated_or_failed_cases(self):
        validation.require_phase(self.report(), 'offscreen', 'current')
        for change in (lambda r:r.pop('executed'), lambda r:r['executed'].pop(),
                       lambda r:r['executed'].append(r['executed'][0]),
                       lambda r:r.update(executed=['test_different.Case.test_one']*2),
                       lambda r:r.update(run_id='old'), lambda r:r.pop('run_id'),
                       lambda r:r.update(scope='focused'), lambda r:r.update(platform='cocoa'),
                       lambda r:r.update(passed=False), lambda r:r.update(skipped=1),
                       lambda r:r.update(expected_failures=1), lambda r:r.update(errors=['an error']),
                       lambda r:r.update(failures=['a failure']), lambda r:r['case_timings'].pop(),
                       lambda r:r.update(unhandled_errors=[dict(kind='callback')]),
                       lambda r:r['case_timings'][0].update(seconds=float('nan'))):
            with self.subTest(change=change):
                sample = self.report()
                change(sample)
                with self.assertRaises(ValueError):
                    validation.require_phase(sample, 'offscreen', 'current')

    def test_worker_actual_execution_must_match_its_own_partition(self):
        sample = self.report()
        sample['workers'] = [deepcopy(sample)]
        validation.require_phase(sample, 'offscreen', 'current')
        sample['workers'][0]['executed'] = []
        with self.assertRaises(ValueError):
            validation.require_phase(sample, 'offscreen', 'current')

    def test_ci_report_names_the_actual_failed_case(self):
        sample = self.report()
        sample['failures'] = [sample['executed'][1]]
        with tempfile.TemporaryDirectory() as area:
            output = Path(area)/'junit.xml'
            validation.junit([sample], output)
            cases = ET.parse(output).findall('.//testcase')
            self.assertEqual(len(cases), 2)
            self.assertIsNone(cases[0].find('failure'))
            self.assertIsNotNone(cases[1].find('failure'))
            self.assertEqual(cases[1].get('name'), 'test_two')

    def test_ci_report_preserves_unhandled_errors_and_failure_before_any_test_runs(self):
        sample = self.report()
        sample['unhandled_errors'] = [dict(kind='callback', context='closing fixture', traceback='escaped stack')]
        with tempfile.TemporaryDirectory() as area:
            output = Path(area)/'junit.xml'
            validation.junit([sample], output, 'Preparation failed')
            tree = ET.parse(output)
            self.assertEqual(tree.find('.//error').text, 'escaped stack')
            self.assertEqual(tree.find('.//failure').get('message'), 'Preparation failed')


class ExactInputEvidence(unittest.TestCase):
    def test_every_consumed_ipod_file_and_directory_membership_binds_release_evidence(self):
        with tempfile.TemporaryDirectory() as area:
            root = Path(area).resolve()
            for name in ('inventory.json', 'config.after.cfg', 'device/iPod_Control/iTunes/iTunesDB',
                         'device/iPod_Control/Artwork/ArtworkDB',
                         'device/iPod_Control/Artwork/F1028_1.ithmb',
                         'device/iPod_Control/Device/Preferences'):
                path = root/name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'original')
            wave = root/'wave'
            cdj = root/'cdj'
            empty_manifest = dict(files={})
            with mock.patch('scripts.check_fixtures.ipod_capture', return_value=root), \
                    mock.patch('scripts.check_fixtures.waveform_reference', return_value=(wave, empty_manifest)), \
                    mock.patch('scripts.check_fixtures.cdj_reference', return_value=cdj), \
                    mock.patch.object(validation_inputs.json, 'loads', return_value=empty_manifest):
                initial = validation_inputs.fixture_inputs()
                self.assertEqual(len(initial['ipod']['files']), 6)
                for name in initial['ipod']['files']:
                    with self.subTest(name=name):
                        path = root/name
                        path.write_bytes(b'changed!')
                        self.assertNotEqual(initial, validation_inputs.fixture_inputs())
                        path.write_bytes(b'original')
                added = root/'device/iPod_Control/Artwork/new.ithmb'
                added.write_bytes(b'additional')
                self.assertNotEqual(initial, validation_inputs.fixture_inputs())
                added.unlink()
                original = root/'device/iPod_Control/Device/Preferences'
                original.rename(original.with_name('Renamed'))
                self.assertNotEqual(initial, validation_inputs.fixture_inputs())

    def test_fixture_redirects_and_changes_during_hashing_refuse_evidence(self):
        with tempfile.TemporaryDirectory() as area:
            root = Path(area).resolve()
            folder = root/'Artwork'
            folder.mkdir()
            path = folder/'ArtworkDB'
            path.write_bytes(b'original')
            initial = validation_inputs.fixture_tree_inputs(root, ['Artwork'])
            empty = folder/'empty'
            empty.mkdir()
            self.assertNotEqual(initial, validation_inputs.fixture_tree_inputs(root, ['Artwork']))
            empty.rmdir()
            path.unlink()
            target = root/'external'
            target.write_bytes(b'original')
            path.symlink_to(target)
            with self.assertRaises(ValueError):
                validation_inputs.fixture_tree_inputs(root, ['Artwork'])
            path.unlink()
            path.write_bytes(b'original')
            folder.rename(root/'moved')
            folder.symlink_to(root/'moved', target_is_directory=True)
            with self.assertRaises(ValueError):
                validation_inputs.fixture_tree_inputs(root, ['Artwork'])
            folder.unlink()
            (root/'moved').rename(folder)
            digest = validation_inputs.hashlib.file_digest
            def change_while_hashing(stream, algorithm):
                result = digest(stream, algorithm)
                path.write_bytes(b'changed!')
                return result
            with mock.patch.object(validation_inputs.hashlib, 'file_digest', side_effect=change_while_hashing):
                with self.assertRaisesRegex(ValueError, 'changed during capture'):
                    validation_inputs.fixture_tree_inputs(root, ['Artwork'])

    def test_prose_refresh_cannot_hide_code_test_policy_instruction_or_environment_changes(self):
        original = dict(environment={'python':'same'}, repository={name:dict(
            kind='file', executable=False, sha256='original') for name in (
                'docs/HANDOFF.md', 'README.md', 'desktop/player.py', 'tests/test_player.py',
                'scripts/release-coverage.json', 'AGENTS.md', 'docs/AGENTS.md', 'docs/nested/AGENTS.md',
                '.github/workflows/validation.yml')})
        for name in original['repository']:
            changed = deepcopy(original)
            changed['repository'][name]['sha256'] = 'changed'
            with self.subTest(name=name):
                self.assertEqual(validation_inputs.same_software(original, changed),
                                 name in ('docs/HANDOFF.md', 'README.md'))
        changed = deepcopy(original)
        changed['environment']['python'] = 'different'
        self.assertFalse(validation_inputs.same_software(original, changed))
        for field,value in (('kind','symlink'),('executable',True)):
            changed = deepcopy(original)
            changed['repository']['docs/HANDOFF.md'][field] = value
            self.assertFalse(validation_inputs.same_software(original, changed))

    def test_documentation_refresh_requires_a_fresh_passing_check_and_exact_recheck(self):
        original = dict(environment={'python':'same'}, repository={
            'docs/HANDOFF.md':dict(kind='file', executable=False, sha256='original')})
        changed = deepcopy(original)
        changed['repository']['docs/HANDOFF.md']['sha256'] = 'updated'
        with tempfile.TemporaryDirectory() as area:
            receipt = Path(area)/'release.json'
            for code in (37, 0):
                record = dict(inputs=deepcopy(original), run_id='qualified', stages=[dict(name='layout')])
                with mock.patch.object(validation, 'RECEIPT', receipt), \
                        mock.patch.object(validation, 'run_stage', return_value=dict(name='layout', exit_code=code)) as stage, \
                        mock.patch.object(validation_inputs, 'capture', return_value=changed):
                    if code:
                        with self.assertRaisesRegex(ValueError, 'Documentation check failed'):
                            validation.refresh_documentation(record, changed)
                        self.assertEqual(record['inputs'], original)
                    else:
                        validation.refresh_documentation(record, changed)
                        self.assertEqual(json.loads(receipt.read_text())['inputs'], changed)
                    self.assertEqual(stage.call_count, 1)
                    self.assertEqual(stage.call_args.args[:2], ('layout', validation.static_commands()['layout']))

    def test_environment_identity_survives_receipt_serialization_without_type_drift(self):
        environment = validation_inputs.environment_inputs()
        self.assertEqual(json.loads(json.dumps(environment)), environment)

    def test_changed_installed_pin_fails_environment_admission(self):
        with tempfile.TemporaryDirectory() as area:
            root = Path(area)
            (root/'requirements.txt').write_text('-r dependencies.txt\n')
            (root/'dependencies.txt').write_text('example==1.2.3\n')
            with mock.patch.object(validation_inputs.metadata, 'version', return_value='1.2.3'):
                validation_inputs.verify_pins(root)
            with mock.patch.object(validation_inputs.metadata, 'version', return_value='1.2.4'):
                with self.assertRaisesRegex(ValueError, 'installed 1.2.4'):
                    validation_inputs.verify_pins(root)
            (root/'dependencies.txt').write_text('example>=1.2.3\n')
            with self.assertRaisesRegex(ValueError, 'exactly pinned'):
                validation_inputs.verify_pins(root)

    def test_uncommitted_new_deleted_executable_and_symlink_inputs_change_identity(self):
        with tempfile.TemporaryDirectory(prefix='soundbox-evidence-') as area:
            root = Path(area)
            subprocess.run(['git', 'init', '-q', str(root)], check=True)
            path = root/'tracked.py'
            path.write_text('original\n')
            subprocess.run(['git', 'add', 'tracked.py'], cwd=root, check=True)
            initial = validation_inputs.repository_inputs(root)
            path.write_text('changed\n')
            changed = validation_inputs.repository_inputs(root)
            self.assertNotEqual(initial, changed)
            path.chmod(0o755)
            self.assertNotEqual(changed, validation_inputs.repository_inputs(root))
            path.unlink()
            deleted = validation_inputs.repository_inputs(root)
            self.assertIn('tracked.py', deleted)
            self.assertNotEqual(initial, deleted)
            (root/'new.py').write_text('new\n')
            self.assertIn('new.py', validation_inputs.repository_inputs(root))
            (root/'link.py').symlink_to('new.py')
            linked = validation_inputs.repository_inputs(root)
            (root/'link.py').unlink()
            (root/'link.py').symlink_to('tracked.py')
            self.assertNotEqual(linked, validation_inputs.repository_inputs(root))

    def test_ignored_private_state_is_not_part_of_repository_snapshot(self):
        with tempfile.TemporaryDirectory() as area:
            root = Path(area)
            subprocess.run(['git', 'init', '-q', str(root)], check=True)
            (root/'.gitignore').write_text('private/\n')
            initial = validation_inputs.repository_inputs(root)
            (root/'private').mkdir()
            (root/'private'/'account').write_text('private fixture bytes')
            self.assertEqual(initial, validation_inputs.repository_inputs(root))

    def test_old_green_receipt_refuses_changed_source_or_native_binary(self):
        with tempfile.TemporaryDirectory() as area:
            receipt = Path(area)/'release.json'
            receipt.write_text(json.dumps(dict(version=1, status='passed', render=True,
                inputs={'repository':'original'}, artifacts={'native':'original'})))
            with mock.patch.object(validation, 'RECEIPT', receipt), \
                    mock.patch.object(validation_inputs, 'capture', return_value={'repository':'changed'}):
                with self.assertRaisesRegex(ValueError, 'exact inputs'):
                    validation.verify_current()
            with mock.patch.object(validation, 'RECEIPT', receipt), \
                    mock.patch.object(validation_inputs, 'capture', return_value={'repository':'original'}), \
                    mock.patch.object(validation, 'artifact_inputs', return_value={'native':'changed'}):
                with self.assertRaisesRegex(ValueError, 'exact inputs'):
                    validation.verify_current()


class FaultDetectionEvidence(unittest.TestCase):
    def test_assertion_catches_fault_but_crash_error_skip_or_survivor_gets_no_credit(self):
        selector = 'test_guard.Contract.test_refusal'
        report = dict(scope='focused', selected=[selector], executed=[selector], ran=1,
                      passed=False, skipped=0, expected_failures=0, errors=[], failures=[selector])
        self.assertTrue(check_detection(report, selector, 1))
        for change in (lambda r:r.update(passed=True), lambda r:r.update(errors=[selector]),
                       lambda r:r.update(failures=[]), lambda r:r.update(skipped=1),
                       lambda r:r.update(expected_failures=1), lambda r:r.update(ran=0),
                       lambda r:r.update(executed=[]), lambda r:r.update(selected=['different'])):
            sample = deepcopy(report)
            change(sample)
            self.assertFalse(check_detection(sample, selector, 1))
        for code in (0, 37, -9):
            self.assertFalse(check_detection(report, selector, code))

    def test_each_declared_fault_changes_only_disposable_source_and_compiles(self):
        root = Path(__file__).resolve().parents[1]
        for fault in FAULTS:
            with self.subTest(fault=fault['name']):
                path = root/fault['path']
                source = path.read_text()
                modified = mutated_source(source, fault)
                self.assertNotEqual(modified, source)
                compile(modified, str(path), 'exec')
                self.assertEqual(path.read_text(), source)

    def test_changed_fault_target_is_an_error_instead_of_silent_success(self):
        with self.assertRaisesRegex(ValueError, 'exactly once'):
            mutated_source('unrelated = 1\n', FAULTS[1])


class RequiredWorkflowEvidence(unittest.TestCase):
    def test_missing_workflow_cannot_be_hidden_by_unrelated_green_tests(self):
        with tempfile.TemporaryDirectory() as area:
            root = Path(area)
            (root/'scripts').mkdir()
            (root/'scripts/release-coverage.json').write_text(json.dumps(dict(version=1, contracts=[
                dict(name='Preserve data', proves='Exact durable values after recovery',
                     selectors=['test_recovery.Case.test_values'])])))
            with self.assertRaisesRegex(ValueError, 'no executed test'):
                validation.coverage_results([dict(executed=['test_unrelated.Case.test_green'])], root)
            covered = validation.coverage_results([dict(executed=['test_recovery.Case.test_values'])], root)
            self.assertEqual(covered[0]['name'], 'Preserve data')

    def test_empty_contract_catalog_cannot_claim_release_coverage(self):
        with tempfile.TemporaryDirectory() as area:
            root = Path(area)
            (root/'scripts').mkdir()
            (root/'scripts/release-coverage.json').write_text('{"version":1,"contracts":[]}')
            with self.assertRaises(ValueError):
                validation.coverage_results([], root)

    def test_local_stage_environment_owns_qt_platform_and_run_identity(self):
        with tempfile.TemporaryDirectory(dir=validation.DIRECTORY) as area, \
                mock.patch.object(validation, 'DIRECTORY', Path(area)):
            code = 'import os; assert os.environ["QT_QPA_PLATFORM"]=="cocoa"; assert os.environ["SOUNDBOX_VALIDATION_RUN"]=="owned"'
            with mock.patch.dict(os.environ, QT_QPA_PLATFORM='wrong', SOUNDBOX_VALIDATION_RUN='old'):
                row = validation.run_stage('environment', [os.sys.executable, '-c', code], 'owned', 'cocoa')
            self.assertEqual(row['exit_code'], 0)


class GateFailureLifecycle(unittest.TestCase):
    def test_capture_failure_replaces_an_older_green_receipt_before_any_stage(self):
        with tempfile.TemporaryDirectory(dir=validation.DIRECTORY) as area:
            directory = Path(area)
            receipt = directory/'release.json'
            receipt.write_text('{"status":"passed","run_id":"old"}')
            with mock.patch.object(validation, 'DIRECTORY', directory), \
                    mock.patch.object(validation, 'RECEIPT', receipt), \
                    mock.patch.object(validation.inputs, 'capture', side_effect=OSError('Input capture failed')), \
                    mock.patch.object(validation, 'run_stage') as stage:
                self.assertEqual(validation.release(SimpleNamespace(workers=1)), 1)
            record = json.loads(receipt.read_text())
            self.assertEqual(record['status'], 'failed')
            self.assertNotEqual(record['run_id'], 'old')
            self.assertIn('Input capture failed', record['error'])
            stage.assert_not_called()

    def test_failed_preparation_joins_other_stages_and_credits_no_tests(self):
        with tempfile.TemporaryDirectory(dir=validation.DIRECTORY) as area:
            directory = Path(area)
            receipt = directory/'release.json'
            marker = directory/'joined'
            commands = {
                'broken':[os.sys.executable, '-c', 'raise SystemExit(37)'],
                'other':[os.sys.executable, '-c',
                         'from pathlib import Path; import sys; Path(sys.argv[1]).touch()', str(marker)],
            }
            with mock.patch.object(validation, 'DIRECTORY', directory), \
                    mock.patch.object(validation, 'RECEIPT', receipt), \
                    mock.patch.object(validation, 'static_commands', return_value=commands), \
                    mock.patch.object(validation, 'run_faults') as faults:
                self.assertEqual(validation.release(SimpleNamespace(workers=1)), 1)
            self.assertTrue(marker.exists())
            record = json.loads(receipt.read_text())
            self.assertEqual(record['status'], 'failed')
            self.assertEqual({row['name']:row['exit_code'] for row in record['stages']},
                             {'broken':37, 'other':0})
            self.assertNotIn('tests', record)
            faults.assert_not_called()


class AssertionAdmission(unittest.TestCase):
    def child(self, code, *arguments, flags=(), optimize=None):
        environment = dict(os.environ)
        environment.pop('PYTHONOPTIMIZE', None)
        if optimize is not None:
            environment['PYTHONOPTIMIZE'] = optimize
        return subprocess.run([sys.executable, *flags, '-c', code, *map(str, arguments)],
            cwd=validation.ROOT, env=environment, capture_output=True, text=True, timeout=15)

    def test_optimized_direct_and_programmatic_release_cannot_credit_or_replace_receipt(self):
        code = '''
import json,sys
from pathlib import Path
from types import SimpleNamespace
from scripts import validation
root=Path(sys.argv[1]);action=sys.argv[2]
validation.DIRECTORY=root
validation.RECEIPT=root/'release.json'
validation.inputs.capture=lambda:dict(repository={},environment={})
def forbidden(*args,**kwargs):
    (root/'stage-ran').write_text('Forbidden stage')
    raise RuntimeError('A validation stage ran without assertion admission')
validation.run_stage=forbidden
try:
    if action=='release':validation.release(SimpleNamespace(workers=1))
    elif action=='verify':validation.verify_current()
    else:
        sys.argv=['validation','--verify']
        validation.main()
except ValueError as error:
    print(str(error),file=sys.stderr)
    raise SystemExit(2)
raise SystemExit('Optimized validation was admitted')
'''
        for flags, optimize in ((('-O',), None), (('-OO',), '0'), ((), '1')):
            for action in ('release', 'verify', 'main'):
                with self.subTest(flags=flags, optimize=optimize, action=action), tempfile.TemporaryDirectory() as area:
                    root = Path(area)
                    receipt = root/'release.json'
                    original = b'{"version":1,"status":"passed","sentinel":"retained original"}'
                    receipt.write_bytes(original)
                    result = self.child(code, root, action, flags=flags, optimize=optimize)
                    self.assertEqual(result.returncode, 2, result.stdout+result.stderr)
                    self.assertIn('Python assertions must be enabled', result.stderr)
                    self.assertFalse((root/'stage-ran').exists())
                    self.assertEqual(receipt.read_bytes(), original)

    def test_focused_entry_refuses_optimization_before_cases_but_normal_zero_runs(self):
        code = '''
import sys,unittest
from pathlib import Path
from scripts import check_tests
root=Path(sys.argv[1])
class GeneratedCase(unittest.TestCase):
    def test_runs(self):
        (root/'case-ran').write_text('Executed actual generated case')
        self.assertEqual(2+2,4)
check_tests.focused_cases=lambda _selectors:[GeneratedCase('test_runs')]
sys.argv=['generated','--focus','test_generated.GeneratedCase.test_runs','--report',str(root/'report.json')]
try:
    raise SystemExit(check_tests.main())
except ValueError as error:
    print(str(error),file=sys.stderr)
    raise SystemExit(2)
'''
        for flags, optimize, accepted in ((('-O',), None, False), ((), '1', False),
                                          ((), '0', True), ((), None, True)):
            with self.subTest(flags=flags, optimize=optimize), tempfile.TemporaryDirectory() as area:
                root = Path(area)
                result = self.child(code, root, flags=flags, optimize=optimize)
                self.assertEqual(result.returncode, 0 if accepted else 2, result.stdout+result.stderr)
                self.assertEqual((root/'case-ran').exists(), accepted)
                self.assertEqual((root/'report.json').exists(), accepted)
                if accepted:
                    report = json.loads((root/'report.json').read_bytes())
                    self.assertTrue(report['passed'])
                    self.assertEqual(report['ran'], 1)
                    self.assertEqual(report['executed'], report['selected'])
                else:
                    self.assertIn('Python assertions must be enabled', result.stderr)

    def test_cli_bootstrap_and_owned_probe_construction_refuse_optimization(self):
        for script in ('validation.py', 'check_tests.py'):
            for flags, optimize, accepted in ((('-O',), None, False), ((), '1', False), ((), '0', True)):
                with self.subTest(script=script, flags=flags, optimize=optimize):
                    code = "import runpy,sys;target=sys.argv[1];sys.argv=[target,'--help'];runpy.run_path(target,run_name='__main__')"
                    result = self.child(code, validation.ROOT/'scripts'/script, flags=flags, optimize=optimize)
                    self.assertEqual(result.returncode == 0, accepted, result.stdout+result.stderr)
                    self.assertIn('usage:' if accepted else 'Python assertions must be enabled',
                                  result.stdout if accepted else result.stderr)
        code = '''
from scripts.check_tests import qt_test_python_command
try:qt_test_python_command("assert False, 'This payload must retain assertions'")
except ValueError as error:
    print(error)
    raise SystemExit(2)
raise SystemExit('Optimized probe construction was admitted')
'''
        result = self.child(code, optimize='1')
        self.assertEqual(result.returncode, 2, result.stdout+result.stderr)
        self.assertIn('Python assertions must be enabled', result.stdout)
        code = '''
import subprocess
from scripts.check_tests import qt_test_python_command
command=qt_test_python_command("assert False, 'Generated assertion remains active'",platform='offscreen')
result=subprocess.run(command,capture_output=True,text=True,timeout=5)
print(result.stderr)
raise SystemExit(result.returncode)
'''
        result = self.child(code, optimize='0')
        self.assertEqual(result.returncode, 1, result.stdout+result.stderr)
        self.assertIn('AssertionError: Generated assertion remains active', result.stdout)

    def test_environment_fingerprint_binds_actual_and_inherited_optimization(self):
        with mock.patch.object(validation_inputs, 'tool_inputs', return_value={}), \
                mock.patch.object(validation_inputs.metadata, 'distributions', return_value=[]), \
                mock.patch.dict(os.environ, {'PYTHONOPTIMIZE': '0'}):
            baseline = validation_inputs.environment_inputs()
            self.assertEqual(baseline['optimization'], dict(level=sys.flags.optimize, inherited='0'))
            validation_inputs.require_assertions_enabled()
            with mock.patch.object(validation_inputs.sys, 'flags', SimpleNamespace(optimize=1)):
                changed = validation_inputs.environment_inputs()
                self.assertNotEqual(changed, baseline)
                with self.assertRaisesRegex(ValueError, 'Python assertions'):
                    validation_inputs.require_assertions_enabled()
            with mock.patch.dict(os.environ, {'PYTHONOPTIMIZE': '1'}):
                changed = validation_inputs.environment_inputs()
                self.assertNotEqual(changed, baseline)
                with self.assertRaisesRegex(ValueError, 'Python assertions'):
                    validation_inputs.require_assertions_enabled()
