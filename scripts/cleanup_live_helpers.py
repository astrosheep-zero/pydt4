#!/usr/bin/env python3
"""Revoke both helper identities; remove only verified generated helper bundles.

This is deliberately independent of DEVONthink liveness. It never sends events,
quits DEVONthink, kills another process, or removes databases/result evidence.
"""
import json
from datetime import datetime
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
IDS = ['ai.pydt4.live-tests', 'ai.pydt.live-tests']
NAMES = ['Pydt4LiveTests.app', 'PydtLiveTests.app']


def main():
    results = []
    for bundle in IDS:
        result = subprocess.run(['tccutil', 'reset', 'AppleEvents', bundle], capture_output=True, text=True)
        results.append({'bundle_id': bundle, 'exit_code': result.returncode,
                        'stdout': result.stdout.strip(), 'stderr': result.stderr.strip()})
    common = Path(subprocess.check_output(['git', 'rev-parse', '--path-format=absolute', '--git-common-dir'], cwd=ROOT, text=True).strip())
    roots = sorted({ROOT / 'build', common.parent / 'build'})
    removed = []
    errors = []
    candidates = [root / name for root in roots for name in NAMES]
    for app in candidates:
        if not app.exists():
            continue
        try:
            info = plistlib.loads((app / 'Contents/Info.plist').read_bytes())
            if info.get('CFBundleIdentifier') not in IDS:
                raise ValueError('Refusing to remove a bundle with an unexpected identity')
            processes = subprocess.check_output(['ps', '-axo', 'command'], text=True)
            if any(str(app / 'Contents/MacOS') in line for line in processes.splitlines()):
                raise ValueError('Helper is still running; refusing to kill it or remove its bundle')
            shutil.rmtree(app)
            removed.append(str(app))
        except Exception as exc:
            errors.append({'path': str(app), 'error': repr(exc)})
    for root in roots:
        for name in ['live-test-entitlements.plist', 'live-entitlements.plist']:
            path = root / name
            if path.is_file():
                path.unlink()
    remaining = [str(p) for p in candidates if p.exists()]
    outcomes = {}
    for result in results:
        if result['exit_code'] == 0:
            outcomes[result['bundle_id']] = 'revoked'
        elif (result['exit_code'] == 64 and '-10814' in result['stderr']
              and 'No such bundle identifier' in result['stderr'] and not remaining):
            # Human explicitly accepts an unregistered legacy identity as absent.
            # Preserve the raw failure; NEVER manufacture/register a helper to reset it.
            outcomes[result['bundle_id']] = 'unregistered_no_app_artifact'
        else:
            outcomes[result['bundle_id']] = 'error'
    payload = {'cleaned_at': datetime.now().astimezone().isoformat(),
               'bundle_ids_checked': IDS,
               'bundle_ids_reset': [r['bundle_id'] for r in results if r['exit_code'] == 0],
               'identity_outcomes': outcomes,
               'reset_exit_codes': [r['exit_code'] for r in results],
               'reset_results': results, 'apps_removed': removed,
               'apps_remaining': remaining, 'errors': errors}
    target = ROOT / 'build/helper-cleanup.json'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2) + '\n')
    print(json.dumps(payload, sort_keys=True))
    return int('error' in outcomes.values() or bool(errors) or bool(remaining))


if __name__ == '__main__':
    sys.exit(main())
