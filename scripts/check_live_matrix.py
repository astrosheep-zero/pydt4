#!/usr/bin/env python3
"""Validate target-specific command coverage and real-event evidence."""
from __future__ import annotations

import argparse
import ast
from collections import Counter
import hashlib
import gzip
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pydt4.sdef import COMMANDS, BUNDLE_IDS, TerminologyProfile

STATUSES = {'passed', 'defect', 'not_tested'}
CATEGORIES = {'safety', 'modal', 'edition', 'ui_permission', 'app_unresponsive'}
MATRIX_ROW = r'^\| `(\w+)` \| (passed|defect|not_tested) \|'
ARCHIVED_MATRIX_RUN = 'historical-dt3-main-matrix'
ARCHIVED_DT4_MATRIX = 'historical-dt4-4.4.2-matrix'
DT442_CORE_ARCHIVE = 'core-source-02ca533.json.gz'
ARCHIVED_CORE = {
    ('dt3', 'historical-dt3-core'): 'core-source-2715e36.json.gz',
    ('dt4', 'historical-dt4-4.4.2-core'): DT442_CORE_ARCHIVE,
}
PUBLIC_RUNS = {ARCHIVED_MATRIX_RUN, ARCHIVED_DT4_MATRIX} | {run for _, run in ARCHIVED_CORE}
DT442_SDEF = {'DEVONthink.sdef': '59aa16266fce130803c070a1de54b0012b9e589b09ce4b2449f3f795da6283b0'}
ARCHIVE_DIR = ROOT / 'docs/compatibility'
CORE_COMMANDS = {'createDatabaseCmd', 'openDatabaseCmd', 'createCmd', 'searchCmd',
                 'getRecordWithUUIDCmd', 'importCmd', 'indexCmd', 'exportCmd',
                 'openWindowCmd', 'openTabCmd'}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def archive_sources(name):
    return json.loads(gzip.decompress((ARCHIVE_DIR / name).read_bytes()))


def archived_dt4_commands(sources):
    # Read literal data only; do not import or execute the historical source.
    def literal(path, name, sha256):
        source = sources[path]
        require(hashlib.sha256(source.encode()).hexdigest() == sha256, 'Historical DT4 terminology source differs')
        tree = ast.parse(source)
        value = next(node.value for node in tree.body if isinstance(node, ast.Assign)
                     and any(isinstance(t, ast.Name) and t.id == name for t in node.targets))
        return ast.literal_eval(value)

    base = literal('pydt4/sdef.py', 'COMMANDS', '432999fde8d7b5772e75cac69f8cbe342749167093a91871492d508fc649498f')
    definitions = literal('pydt4/_terminology_data.py', 'DEFINITIONS',
                          'f423af1edab282578f9c3e05803d04b16d173a1ea34ed920cd66f7f19eb014fb')
    commands = {**definitions['extensions']['dt4']['commands'], **base, **definitions['dt4']['new_commands']}
    require(len(commands) == 144, 'Historical DT4 profile differs from the 144-key boundary')
    return commands


def validate_isolation(meta):
    path = meta.get('database_path', '')
    run = meta.get('run_id')
    require(meta.get('database_uuid') and path.endswith('.dtBase2'), 'Missing isolated database identity')
    if run in PUBLIC_RUNS:
        require(path == f'build/command-validation-{run}/Isolated-{run}.dtBase2',
                'Database was not created under isolated build prefix')
        helper = 'validation-helper'
    else:
        require('/build/command-validation-' in path, 'Database was not created under isolated build prefix')
        helper = 'ai.pydt4.live-tests'
    require(meta.get('transport') == f'native AEBridge, entitled {helper} helper', 'Unexpected transport provenance')


def validate(data, report=None, *, require_hygiene=True):
    meta = data.get('metadata', {})
    if meta.get('suite_kind') == 'core':
        return validate_core(data, report, require_hygiene=require_hygiene)
    target = meta.get('target', 'dt3')
    run = meta.get('run_id')
    archived_dt3 = run == ARCHIVED_MATRIX_RUN
    archived_dt4 = run == ARCHIVED_DT4_MATRIX
    require(target in BUNDLE_IDS and (not archived_dt3 or target == 'dt3')
            and (not archived_dt4 or target == 'dt4'), 'Invalid matrix target')
    require(len(COMMANDS) == 93, 'Dictionary changed: review the coverage boundary')
    if archived_dt3:
        expected = COMMANDS
        suite = gzip.decompress((ARCHIVE_DIR / 'live-commands-dt3-3.9.18.py.gz').read_bytes())
    elif archived_dt4:
        sources = archive_sources(DT442_CORE_ARCHIVE)
        require(meta.get('dictionary_version') == meta.get('devonthink_version') == '4.4.2'
                and meta.get('dictionary_sha256') == DT442_SDEF, 'Historical DT4 dictionary mismatch')
        expected = archived_dt4_commands(sources)
        suite = sources['tests/live_commands.py'].encode()
    else:
        expected = TerminologyProfile(target).commands
        suite = (ROOT / 'tests/live_commands.py').read_bytes()
    rows = data.get('results', [])
    keys = [r.get('command') for r in rows]
    actual = set(keys)
    require(len(keys) == len(actual), 'Duplicate command rows')
    missing, extra = expected.keys() - actual, actual - expected.keys()
    require(not missing and not extra, f'Coverage mismatch: missing={sorted(missing)}, extra={sorted(extra, key=str)}')
    require(data.get('complete') is True, f'Incomplete live run; do not claim {len(expected)}/{len(expected)} coverage')
    require(all(r.get('status') in STATUSES for r in rows), 'Invalid status')
    counts = dict(Counter(r['status'] for r in rows))
    require(data.get('counts') == counts, 'Reported status counts disagree with actual rows')
    for row in rows:
        key = row['command']
        spec = expected[key]
        events = row.get('events', [])
        target_events = [e for e in events if e.get('class') == spec['AppleEventClassCode'] and e.get('id') == spec['AppleEventCode']]
        assertions = row.get('assertions', [])
        if row['status'] == 'passed':
            require(any(e.get('ok') is True for e in target_events), f'{key}: no successful native target event')
            require(bool(assertions) and all(a.get('ok') is True for a in assertions), f'{key}: missing/failing semantic assertions')
            require(all(a.get('assertion') for a in assertions), f'{key}: unnamed assertion')
            require(row.get('test', '').startswith('test_') or key in {'createCmd', 'createDatabaseCmd'}, f'{key}: missing reproducible case')
        elif row['status'] == 'defect':
            require(bool(target_events), f'{key}: target command never ran; this is a harness failure, not a defect')
            require(row.get('error') and row.get('traceback') and row.get('test') and row.get('reproduce'), f'{key}: missing exact reproduction')
            require(not row['error'].startswith(('AttributeError(', 'KeyError(', 'NotImplementedError(')), f'{key}: unresolved harness error')
            require(any(e.get('ok') is False for e in target_events) or any(a.get('ok') is False for a in assertions), f'{key}: no actual failure/mismatch evidence')
        else:
            require(row.get('category') in CATEGORIES, f'{key}: exclusion category is missing')
            require(len(row.get('reason', '')) >= 90 and bool(row.get('evidence')), f'{key}: no concrete exclusion evidence')
            if spec['AppleEventClassCode'] == 'OETS' and row['category'] == 'ui_permission':
                require(target_events, f'{key}: UI exclusion requires an attempted native target event')
        if target_events:
            require(all(e.get('started') and isinstance(e.get('seconds'), (float, int)) for e in target_events), f'{key}: missing real-event timing')
    validate_isolation(meta)
    require(meta.get('devonthink_version') and meta.get('macos') and meta.get('started'), 'Missing environment/date provenance')
    require(not meta.get('diagnostic_only'), 'Diagnostic subset cannot be a full-suite report')
    require(not meta.get('fatal_error') and not meta.get('unresponsive_evidence'), 'Run has a fatal/live-application blocker')
    require(meta.get('suite_sha256') == hashlib.sha256(suite).hexdigest(), 'Evidence belongs to a different live suite revision')
    if require_hygiene:
        validate_hygiene(data)
    if report is not None:
        table = re.findall(MATRIX_ROW, report, re.MULTILINE)
        require(len(table) == len(expected) and len(dict(table)) == len(expected),
                f'Human report must list all {len(expected)} keys exactly once')
        require(dict(table) == {r['command']: r['status'] for r in rows}, 'Human and machine matrices disagree')
    return {'commands': len(rows), 'counts': counts,
            'commands_with_native_event': sum(bool(r.get('events')) for r in rows),
            'passed_assertions': sum(len(r.get('assertions', [])) for r in rows if r['status'] == 'passed')}


def validate_hygiene(data):
    meta = data['metadata']
    require(not meta.get('cleanup_error') and not meta.get('cleanup_errors'), 'Live app cleanup failed')
    require(meta.get('database_state_restored') is True, 'Original open-database set was not restored')
    hygiene = data.get('helper_cleanup', {})
    ids = (['validation-helper', 'legacy-validation-helper'] if meta.get('run_id') in PUBLIC_RUNS
           else ['ai.pydt4.live-tests', 'ai.pydt.live-tests'])
    require(hygiene.get('bundle_ids_checked') == ids, 'Both helper identities must be checked')
    require(hygiene.get('apps_remaining') == [] and not hygiene.get('errors'), 'Helper app cleanup is incomplete')
    results = hygiene.get('reset_results', [])
    require([r.get('bundle_id') for r in results] == ids, 'Missing raw tccutil output')
    require(results[0]['exit_code'] == 0, 'Current helper AppleEvents approval was not revoked')
    legacy = results[1]
    legacy_absent = legacy['exit_code'] == 64 and '-10814' in legacy.get('stderr', '') and 'No such bundle identifier' in legacy.get('stderr', '')
    require(legacy['exit_code'] == 0 or legacy_absent, 'Legacy identity was neither reset nor confirmed unregistered')
    require(hygiene.get('reset_exit_codes') == [r['exit_code'] for r in results], 'Raw cleanup exit codes disagree')


def validate_core(data, report=None, *, require_hygiene=True):
    meta = data.get('metadata', {})
    rows = data.get('results', [])
    keys = [row.get('command') for row in rows]
    require(data.get('complete') is True and len(keys) == len(CORE_COMMANDS) and set(keys) == CORE_COMMANDS,
            'Incomplete version-specific core coverage')
    require(not meta.get('diagnostic_only'), 'Diagnostic subset is not core proof')
    require(all(row.get('status') == 'passed' for row in rows) and data.get('counts') == {'passed': len(CORE_COMMANDS)},
            'Core behavior has a defect or blocker; it is not a pass')
    target = meta.get('target')
    require(target in BUNDLE_IDS and meta.get('bundle_id') == BUNDLE_IDS[target], 'Wrong/missing explicit live target')
    # Published runs prove their archived source; fresh runs must match this checkout.
    archive_name = ARCHIVED_CORE.get((target, meta.get('run_id')))
    archived_dict = ('4.4.2', DT442_SDEF) if archive_name and target == 'dt4' else None
    files = sorted((ROOT / 'pydt4').glob('*.py')) + [ROOT / 'tests' / name for name in ['live_compatibility.py', 'live_commands.py', 'live_support.py']]
    sources = {str(p.relative_to(ROOT)): p.read_bytes() for p in files}
    if archive_name:
        archived = archive_sources(archive_name)
        require(set(archived) <= set(sources), 'Historical core source inventory differs')
        sources = {name: text.encode() for name, text in archived.items()}
    require(meta.get('source_sha256') == {name: hashlib.sha256(content).hexdigest() for name, content in sources.items()}, 'Core evidence belongs to different source revisions')
    require(meta.get('suite_sha256') == hashlib.sha256(sources['tests/live_commands.py']).hexdigest(), 'Core evidence belongs to a different live suite revision')
    definitions = json.loads((ROOT / 'docs/compatibility/dictionaries.json').read_text())[target]
    expected_ver, expected_sha = archived_dict or (definitions['version'], {s['file']: s['sha256'] for s in definitions['sources']})
    require(meta.get('dictionary_version') == meta.get('devonthink_version') == expected_ver, 'Dictionary/application version mismatch')
    require(meta.get('dictionary_sha256') == expected_sha, 'Different installed dictionary revision')
    require(meta.get('application_pid') and meta.get('application_path') and meta.get('macos') and meta.get('started') and meta.get('finished'), 'Missing live environment provenance')
    validate_isolation(meta)
    require(not meta.get('fatal_error') and not meta.get('unresponsive_evidence'), 'Core run has a fatal blocker')
    require(meta.get('database_state_restored') is True and meta.get('window_state_restored') is True, 'Original database/window state was not restored')
    for row in rows:
        spec = COMMANDS[row['command']]
        events = [event for event in row.get('events', []) if event.get('class') == spec['AppleEventClassCode'] and event.get('id') == spec['AppleEventCode']]
        require(any(event.get('ok') is True and event.get('started') and isinstance(event.get('seconds'), (int, float)) for event in events), f"{row['command']}: no successful timed native event")
        assertions = row.get('assertions', [])
        require(assertions and all(a.get('ok') is True and a.get('assertion') for a in assertions), f"{row['command']}: missing/failing semantic assertions")
    required = {'Negative scoped search returns no matches', 'exclude_subgroups excludes the nested hit',
                'Batched UUID/name/type columns align with updated record', 'Version-specific smart-group collection finds created group',
                'Import preserves local fixture contents', 'Exported file matches updated body exactly',
                'force/enforcement opens a distinct second window', 'Explicit in_ routes tab to the owned window'}
    actual = {a['assertion'] for row in rows for a in row['assertions']}
    require(required <= actual, 'Missing required core semantic behavior')
    if require_hygiene:
        validate_hygiene(data)
        require(data['helper_cleanup'].get('cleaned_at', '') >= meta['finished'], 'Final helper cleanup predates this run')
    if report is not None:
        table = re.findall(MATRIX_ROW, report, re.MULTILINE)
        require(len(table) == len(CORE_COMMANDS) and dict(table) == {r['command']: r['status'] for r in rows}, 'Core human/machine matrices disagree')
    return {'target': target, 'version': meta['devonthink_version'], 'commands': len(rows), 'counts': data['counts'],
            'passed_assertions': sum(len(row['assertions']) for row in rows)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path', nargs='?', type=Path, default=ROOT / 'docs/live-validation/results.json')
    parser.add_argument('--report', type=Path)
    parser.add_argument('--no-hygiene', action='store_true', help='Inspect a raw run before shell/helper cleanup; not delivery verification')
    args = parser.parse_args()
    data = json.loads(args.path.read_text())
    report_path = args.report or args.path.with_name('REPORT.md')
    report = report_path.read_text() if report_path.exists() else None
    try:
        result = validate(data, report, require_hygiene=not args.no_hygiene)
    except ValueError as exc:
        print('INVALID:', exc, file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
