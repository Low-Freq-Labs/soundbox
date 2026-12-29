"""One local/CI release gate: isolated execution, measured stages, exact evidence."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import validation_inputs as inputs
from scripts.validation_sensitivity import FAULTS, run_faults
from scripts.verify_test_reports import verify

PYTHON = sys.executable
RELEASE_PYTHON = (3, 14, 10)
DIRECTORY = ROOT / 'build/check'
RECEIPT = DIRECTORY / 'release.json'
ARTIFACTS = ('build/native/libsoundbox_deck.dylib', 'build/native/libsoundbox_process_guard.dylib',
             'build/native/soundbox-ipod-identity', 'build/cdj/release/soundbox-cdj')


def require_release_python():
    actual = sys.version_info[:3]
    if actual != RELEASE_PYTHON or sys.version_info.releaselevel != 'final':
        expected = '.'.join(map(str, RELEASE_PYTHON))
        raise SystemExit(
            f'Release requires Python {expected}, found {sys.version.split()[0]}. '
            f'Recreate .venv with Python {expected} and install -r requirements.txt '
            '(see docs/getting-started.md).')


def default_workers():
    # Leave cores and RAM for the desktop and each worker's owned helper processes.
    import psutil
    memory_slots = max(1, int(psutil.virtual_memory().available // (1024**3)))
    return min(6, max(1, (os.cpu_count() or 2)-2), memory_slots)


def artifact_inputs(root=ROOT):
    return {name:hashlib.sha256((root/name).read_bytes()).hexdigest() for name in ARTIFACTS}


def static_commands():
    return {
        'dependencies':[PYTHON, 'scripts/validation_inputs.py'],
        'lint':[PYTHON, '-m', 'pyflakes', 'soundbox', 'soundbox_personal', 'desktop',
                'tests', 'scripts', 'research', 'soundbox_app.py'],
        'layout':[PYTHON, 'scripts/check_layout.py'],
        'types':[PYTHON, '-m', 'mypy', 'soundbox/', 'soundbox_personal/'],
        'fixtures':[PYTHON, 'scripts/check_fixtures.py'],
        'native':['./build_native.sh'],
        'cdj':['./build_cdj.sh', '--test'],
    }


def run_stage(name, command, run_id, platform='offscreen'):
    log = DIRECTORY / (name + '.log')
    started = time.monotonic()
    print(f'{name}: running (log: {log.relative_to(ROOT)})', flush=True)
    with log.open('w') as output:
        completed = subprocess.run(command, cwd=ROOT,
            env={**os.environ, 'SOUNDBOX_VALIDATION_RUN':run_id, 'QT_QPA_PLATFORM':platform},
            stdout=output, stderr=subprocess.STDOUT)
    row = dict(name=name, command=command, exit_code=completed.returncode,
               seconds=time.monotonic()-started, log=str(log.relative_to(ROOT)))
    print(f'{name}: ' + ('PASS' if completed.returncode == 0 else 'FAIL') + f' ({row["seconds"]:.1f}s)', flush=True)
    if completed.returncode:
        print(log.read_text()[-16000:], file=sys.stderr)
    return row


def require_phase(report, phase, run_id):
    """Planned names alone are insufficient: reconcile actual test-start events."""
    selected = report.get('selected', [])
    if (report.get('scope') != 'full' or report.get('phase') != phase
            or report.get('platform') != ('cocoa' if phase == 'native' else 'offscreen')
            or report.get('run_id') != run_id or report.get('passed') is not True
            or not selected or len(set(selected)) != len(selected)
            or Counter(report.get('executed', [])) != Counter(selected)
            or report.get('ran') != len(selected) or report.get('skipped') != 0
            or report.get('expected_failures') != 0 or report.get('unhandled_errors') != []):
        raise ValueError('Incomplete, stale or failed actual execution: ' + phase)
    timings = report.get('case_timings', [])
    if (Counter(row['id'] for row in timings) != Counter(selected)
            or any(type(row['seconds']) not in (int, float) or not math.isfinite(row['seconds'])
                   or row['seconds'] < 0 for row in timings)):
        raise ValueError('Incomplete or invalid test timings: ' + phase)
    workers = report.get('workers')
    if workers:
        for worker in workers:
            require_phase(worker, phase, run_id)
    elif report.get('errors') != [] or report.get('failures') != []:
        raise ValueError('A case failed: ' + phase)


def coverage_results(reports, root=ROOT):
    document = json.loads((root/'scripts/release-coverage.json').read_text())
    if (set(document) != {'version', 'contracts'} or document['version'] != 1
            or not isinstance(document['contracts'], list) or not document['contracts']):
        raise ValueError('Release coverage requires version 1 and nonempty contracts')
    ids = {identity for report in reports for identity in report['executed']}
    rows = []
    names = set()
    for contract in document['contracts']:
        if (set(contract) != {'name', 'proves', 'selectors'} or not contract['name']
                or contract['name'] in names or not contract['proves'] or not contract['selectors']
                or len(set(contract['selectors'])) != len(contract['selectors'])):
            raise ValueError('Invalid or duplicate release coverage contract')
        names.add(contract['name'])
        matched = {}
        for selector in contract['selectors']:
            cases = sorted(identity for identity in ids if identity == selector or identity.startswith(selector+'.'))
            if not cases:
                raise ValueError('Release coverage has no executed test: ' + selector)
            matched[selector] = cases
        rows.append(dict(name=contract['name'], proves=contract['proves'], selectors=matched))
    return rows


def junit(reports, destination, gate_error=None):
    """Standard CI output; preserve individual failure identities and timings."""
    suites = ET.Element('testsuites')
    for report in reports:
        cases = report.get('workers') or [report]
        for index, worker in enumerate(cases):
            suite = ET.SubElement(suites, 'testsuite', name=f'{report["phase"]}-{index}')
            timings = {row['id']:row['seconds'] for row in worker.get('case_timings', [])}
            for identity in worker.get('executed', []):
                module, _, name = identity.rpartition('.')
                case = ET.SubElement(suite, 'testcase', classname=module, name=name,
                                     time=str(timings.get(identity, 0)))
                if identity in worker.get('failures', []):
                    ET.SubElement(case, 'failure', message='See phase/worker log')
                if identity in worker.get('errors', []):
                    ET.SubElement(case, 'error', message='See phase/worker log')
                for skipped in worker.get('skipped_cases', []):
                    if skipped['id'] == identity:
                        ET.SubElement(case, 'skipped', message=skipped['reason'])
                if identity in worker.get('expected_failure_cases', []):
                    ET.SubElement(case, 'failure', message='Expected failures are forbidden in the release gate')
                if identity in worker.get('unexpected_success_cases', []):
                    ET.SubElement(case, 'failure', message='Unexpected success; repair the test contract')
            for index, error in enumerate(worker.get('unhandled_errors', [])):
                case = ET.SubElement(suite, 'testcase', classname='unhandled.'+report['phase'],
                                     name=f'{index}: {error["context"]}')
                ET.SubElement(case, 'error', message='Unhandled '+error['kind']).text = error['traceback']
    if gate_error:
        suite = ET.SubElement(suites, 'testsuite', name='release-gate')
        case = ET.SubElement(suite, 'testcase', classname='validation', name='complete-release')
        ET.SubElement(case, 'failure', message=gate_error)
    ET.ElementTree(suites).write(destination, encoding='utf-8', xml_declaration=True)


def verify_summary(record, reports):
    if record.get('tests') != verify(reports):
        raise ValueError('Release test count differs from executed cases')
    if record.get('coverage') != coverage_results(reports):
        raise ValueError('Release coverage differs from executed cases')


def verify_current():
    inputs.require_assertions_enabled()
    require_release_python()
    record = json.loads(RECEIPT.read_text())
    current = inputs.capture()
    if (record.get('status') != 'passed' or record.get('version') != 1
            or not inputs.same_software(record.get('inputs') or {}, current)
            or record.get('artifacts') != artifact_inputs()
            or record.get('fixtures') != inputs.fixture_inputs() or not record.get('render')):
        raise ValueError('No complete passing release receipt for these exact inputs')
    reports = []
    for phase in ('offscreen', 'native'):
        path = DIRECTORY / (phase+'.json')
        if inputs.digest(json.loads(path.read_text())) != record['report_digests'][phase]:
            raise ValueError('Test report changed: ' + phase)
        report = json.loads(path.read_text())
        require_phase(report, phase, record['run_id'])
        reports.append(report)
    verify_summary(record, reports)
    from scripts.validation_sensitivity import check_detection
    faults = record.get('faults', [])
    if len(faults) != len(FAULTS):
        raise ValueError('Missing test-sensitivity evidence')
    for expected, actual in zip(FAULTS, faults):
        if (actual.get('selector') != expected['selector']
                or not check_detection(actual['report'], expected['selector'], actual['exit_code'])):
            raise ValueError('Invalid test-sensitivity evidence')
    if (set(row['name'] for row in record['stages']) != {*static_commands(), 'offscreen', 'render', 'native-ui'}
            or any(row['exit_code'] != 0 for row in record['stages'])):
        raise ValueError('Missing or failed release stages')
    refresh_documentation(record, current)
    print(f'Current exact inputs retain a passing release check: {record["tests"]} cases, '
          f'{len(faults)} detected faults; original run {record["seconds"]:.1f}s.')
    return 0


def refresh_documentation(record, current):
    if record['inputs'] == current:
        return
    if not inputs.same_software(record['inputs'], current):
        raise ValueError('Executable validation inputs changed; run the complete gate')
    row = run_stage('layout', static_commands()['layout'], record['run_id'])
    if row['exit_code'] or inputs.capture() != current:
        raise ValueError('Documentation check failed or inputs changed while checking it')
    record['stages'] = [row if stage['name']=='layout' else stage for stage in record['stages']]
    record['inputs'] = current
    record['documentation_refresh'] = row
    inputs.write_json(RECEIPT, record)


def release(args):
    inputs.require_assertions_enabled()
    require_release_python()
    run_id = uuid.uuid4().hex
    started = time.monotonic()
    record = dict(version=1, run_id=run_id, status='running', render=True,
                  inputs=None, stages=[], faults=[], workers=args.workers)
    inputs.write_json(RECEIPT, record)
    reports = []
    try:
        record['inputs'] = inputs.capture()
        # Independent preparation only; timing-sensitive UI work follows joined builds.
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = [pool.submit(run_stage, name, command, run_id) for name, command in static_commands().items()]
            for future in as_completed(futures):
                record['stages'].append(future.result())
                inputs.write_json(RECEIPT, record)
        if any(row['exit_code'] for row in record['stages']):
            raise ValueError('Preparation failed; no tests or release credited')
        record['fixtures'] = inputs.fixture_inputs()
        record['artifacts'] = artifact_inputs()
        for phase, stage, platform in (('offscreen', 'offscreen', 'offscreen'), ('native', 'native-ui', 'cocoa')):
            report_path = DIRECTORY / (phase+'.json')
            report_path.unlink(missing_ok=True)
            row = run_stage(stage, [PYTHON, 'scripts/check_tests.py', '--phase', phase,
                '--report', str(report_path), '--workers', str(args.workers if phase=='offscreen' else 1)],
                run_id, platform=platform)
            record['stages'].append(row)
            if report_path.exists():
                reports.append(json.loads(report_path.read_text()))
            if row['exit_code']:
                raise ValueError('Test phase failed: ' + phase)
            require_phase(reports[-1], phase, run_id)
            if not inputs.same_software(record['inputs'], inputs.capture()):
                raise ValueError('Inputs changed during validation; later phases were not run')
            if platform == 'offscreen':
                # No global /tmp screenshot shared with other runs.
                render = run_stage('render', [PYTHON, '-m', 'desktop._shot', str(DIRECTORY/'render.png')], run_id)
                record['stages'].append(render)
                if render['exit_code']:
                    raise ValueError('Render smoke failed')
        record['tests'] = verify(reports)
        record['coverage'] = coverage_results(reports)
        record['faults'] = run_faults(DIRECTORY/'sensitivity', baseline_ids={
            identity for report in reports for identity in report['executed']})
        current = inputs.capture()
        if not inputs.same_software(record['inputs'], current):
            raise ValueError('Inputs changed during validation; no release credited')
        refresh_documentation(record, current)
        if inputs.fixture_inputs() != record['fixtures']:
            raise ValueError('Protected offline inputs changed during validation')
        if artifact_inputs() != record['artifacts']:
            raise ValueError('Native helpers changed during validation; no release credited')
        record['report_digests'] = {report['phase']:inputs.digest(report) for report in reports}
        record['status'] = 'passed'
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        record.update(status='failed', error=str(exc))
        print(str(exc), file=sys.stderr)
    finally:
        record['seconds'] = time.monotonic()-started
        inputs.write_json(RECEIPT, record)
        junit(reports, DIRECTORY/'junit.xml', record.get('error'))
    for row in sorted(record['stages'], key=lambda row:-row['seconds']):
        print(f'  {row["seconds"]:7.1f}s  {row["name"]}')
    print(f'RELEASE {record["status"].upper()} in {record["seconds"]:.1f}s; receipt: {RECEIPT.relative_to(ROOT)}')
    return 0 if record['status']=='passed' else 1


def main():
    inputs.require_assertions_enabled()
    require_release_python()
    parser = argparse.ArgumentParser(description=__doc__, epilog=(
        'Development: ./check.sh --focus SELECTOR... or --suite AREA... --level quick|integration|recovery. '
        'Use --list-suites and --plan to inspect focused coverage.'))
    parser.add_argument('--release', action='store_true', help='Complete isolated source release check (default)')
    parser.add_argument('--render', action='store_true', help='Compatibility; every release includes rendering')
    parser.add_argument('--native', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--verify', action='store_true', help='Verify existing complete receipt against current inputs; runs no tests')
    parser.add_argument('--workers', type=int, default=default_workers(), choices=range(1, 7))
    args = parser.parse_args()
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    with (DIRECTORY/'validation.lock').open('w') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error('Another release validation owns build/check')
        if args.verify:
            try:
                return verify_current()
            except (OSError, ValueError, KeyError, TypeError) as exc:
                print(str(exc), file=sys.stderr)
                return 1
        # Qt subprocess platform belongs to the gate, not an inherited terminal setting.
        os.environ['QT_QPA_PLATFORM'] = 'offscreen'
        return release(args)


if __name__ == '__main__':
    raise SystemExit(main())
