#!/usr/bin/env python3
"""Publish a complete live run, retaining native evidence and redacting user DB names.

Fails closed on a diagnostic subset, stale suite, failed cleanup, or blocked run.
Never edits a result to turn it into a pass. Optional blocked attempts remain
separate evidence and never supply missing rows to the complete matrix.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_live_matrix import ARCHIVED_MATRIX_RUN, validate


def digest_file(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def redact(data):
    data = copy.deepcopy(data)
    meta = data['metadata']
    for field in ['initial_databases', 'remaining_databases']:
        rows = meta.pop(field, [])
        # The raw private run retains full identities; committed evidence only
        # proves equality of the before/after database sets, without user names.
        payload = sorted((r['uuid'], r['path']) for r in rows)
        meta[field + '_count'] = len(rows)
        meta[field + '_identity_sha256'] = hashlib.sha256(json.dumps(payload).encode()).hexdigest()
    return data


def cell(text):
    return str(text).replace('|', '\\|').replace('\n', '<br>')


def render_core(data):
    meta = data['metadata']
    lines = ['# DEVONthink version-specific core validation', '',
        f"Target: `{meta['target']}` / `{meta['bundle_id']}`; application {meta['devonthink_version']}, dictionary {meta['dictionary_version']}.",
        f"Run: `{meta['run_id']}`; {meta['started']} → {meta['finished']}.", '',
        f"{len(data['results'])} core commands passed with {sum(len(r['assertions']) for r in data['results'])} semantic assertions. This is not a new 93-command matrix.", '',
        f"Transport: {meta['transport']}. Installed/running bundle: `{meta['application_path']}`.",
        f"Isolated database: `{meta['database_path']}`; UUID `{meta['database_uuid']}`.",
        f"Original database/window state restored: `{meta['database_state_restored']}` / `{meta['window_state_restored']}`.",
        'No production database was opened or migrated. No AI/modal/paid command, process sample, restart or global security change is part of this core suite.', '',
        '## Reproduce', '', '```sh',
        f"scripts/test-live.sh --core --target {meta['target']}",
        '# Serialize live runs; retain the helper and approval until testing is complete.',
        '# Only after final coordination:', 'scripts/test-live.sh --cleanup',
        f"python3 scripts/publish_live_report.py <run-directory> --output docs/compatibility/{meta['target']}",
        '```', '',
        'Before final helper cleanup, inspect raw evidence with `python3 scripts/check_live_matrix.py <run-directory>/results.json --no-hygiene` (not final-delivery proof).', '',
        '## Core behavior', '', '| Command | Status | Reproducible case / assertion |', '| --- | --- | --- |']
    for row in sorted(data['results'], key=lambda r: r['command']):
        lines.append(f"| `{row['command']}` | {row['status']} | `{row['test']}`: {cell(row['assertions'][-1]['assertion'])} |")
    lines.extend(['', '## Provenance', '',
        'All native events, actual/expected assertions, dictionary hashes and exact Python source hashes are retained in `results.json`. Source snapshots and the append-only journal remain beside the isolated DB under ignored `build/`.',
        f"Raw result SHA-256: `{data['provenance']['raw_results_sha256']}`.",
        f"Journal SHA-256: `{data['provenance']['journal_sha256']}`.",
        f"Final helper cleanup: `{data['helper_cleanup']['cleaned_at']}`. Legacy -10814 absence is retained verbatim, not rewritten as success.", '',
        'This core run does not re-adjudicate the historical DT3 defects or test the DT4-only wrappers.', ''])
    return '\n'.join(lines)


def default_output(meta):
    target = meta.get('target', 'dt3')
    if meta.get('suite_kind') == 'core':
        return ROOT / 'docs/compatibility' / target
    directory = ROOT / 'docs/live-validation'
    return directory if meta.get('run_id') == ARCHIVED_MATRIX_RUN else directory / target


def render(data):
    if data['metadata'].get('suite_kind') == 'core':
        return render_core(data)
    meta = data['metadata']
    counts = data['counts']
    rows = data['results']
    attempted = sum(bool(r.get('events')) for r in rows)
    archived = meta['run_id'] == ARCHIVED_MATRIX_RUN
    check_path = default_output(meta).relative_to(ROOT) / 'results.json'
    summary = f"{counts.get('passed', 0)} passed / {counts.get('defect', 0)} defect / {counts.get('not_tested', 0)} not_tested"
    baseline = f"- Tested production baseline: `{meta['source_commit']}`."
    if archived:
        baseline += ' No production `pydt4/` files are changed by this work.'
    lines = [
        '# DEVONthink live command validation', '',
        f"Run: `{meta['run_id']}`. Started **{meta['started']}**, finished **{meta.get('finished', '')}**.", '',
        f'**{len(rows)}/{len(rows)} command keys adjudicated exactly once: {summary}.**',
        f'{attempted} command cases include real native events. `not_tested` is not a pass; attempted-but-unobservable UI and edition rejections are explicitly excluded from the passed count.', '',
        '## Environment and isolation', '',
        f"- DEVONthink {meta['devonthink_version']} (build {meta['devonthink_build']}); `{meta['macos'].replace(chr(10), '; ')}`.",
        baseline,
        f"- New database, created by `DEVONthink.create_database`: `{meta['database_path']}`.",
        f"- Database UUID: `{meta['database_uuid']}`. It was closed after testing; the generated bundle remains ignored under `build/` for inspection.",
        f"- Native transport: {meta['transport']}. No mocked sender and no replacement implementation.",
        f"- Loopback-only HTTP fixture server: `{meta.get('loopback_url')}`; all file/import/export fixtures stay below the same run directory.",
        f"- Original open-database set restored: `{meta.get('database_state_restored')}`. Before/after counts: {meta.get('initial_databases_count')}/{meta.get('remaining_databases_count')}; identity hashes match: `{meta.get('initial_databases_identity_sha256') == meta.get('remaining_databases_identity_sha256')}`.",
        f"- UI preflight permissions (no prompts requested): `{json.dumps(meta.get('ui_observation', {}), sort_keys=True)}`.", '',
        '## How to reproduce', '',
        'Run from this worktree on macOS with DEVONthink running and no pre-existing modal dialog. The signed helper needs its Automation permission approved if macOS requests it; no AppleScript copy/paste or production database selection is required. Do not interact with DEVONthink while the GUI cases open their uniquely owned windows.', '',
        '```sh',
        f"scripts/test-live.sh --matrix --target {meta.get('target', 'dt3')}",
        '# Repeat tests during development with the same helper and approval.',
        '# At final delivery, clean up once before publishing:',
        'scripts/test-live.sh --cleanup',
        'python3 scripts/publish_live_report.py --latest',
        f'python3 scripts/check_live_matrix.py {check_path}',
        'python3 -m unittest discover -s tests -v',
        '```', '',
        'To inspect a new rerun without modifying committed evidence: `python3 scripts/publish_live_report.py --latest --output build/review-report`, followed by `python3 scripts/check_live_matrix.py build/review-report/results.json --report build/review-report/REPORT.md`.', '',
        '`--only commandCmd,...` is diagnostic only and is rejected as full coverage by the checker/publisher. `--probe` creates, closes/reopens, writes, then closes its own unique test DB. `scripts/test-live.sh --cleanup` is an idempotent emergency cleanup independent of DEVONthink responsiveness.', '',
        'The runner fsyncs `events.jsonl` before and after each event and atomically checkpoints `results.json` after every command. `build/latest-command-run.txt` identifies the latest attempt. Each run archives its exact suite source. Process sampling is opt-in via `--sample-process` and may request Developer Tools Access credentials; ordinary runs record it as skipped. When enabled, the sample rejects detected pre-existing `NSAlert.runModal` before mutation. An application timeout stops further mutation after one independent bounded liveness check. Incomplete attempts are retained rather than filled with passes.', '',
        '## What the assertions cover', '',
        'Fixtures include nested groups; tagged/commented text and HTML; indexed/imported local files and folder synchronization; sheet rows/cells; existing custom-metadata definitions (never a new global definition); rich-text merge/conversion; a valid PDF with a real Highlight annotation and selectable text; wiki mentions; reusable template text; and a loopback RSS/HTML/JSON/binary/PNG server. The PNG has valid generated chunk CRCs. Web cache tests wait for an actual image request and a complete rendered DOM.', '',
        'Passed cases assert identities, exact payloads, positive AND negative lookups where appropriate, parent membership, filesystem/xattr content, actual summary text, asynchronous thumbnail creation/removal and actual replacement of a distinct orange-PNG sentinel on update, archive CRCs and retained records—not just lack of an exception. `performRuleCmd` deliberately covers only rejection of a uniquely nonexistent named rule with unchanged fixture state; it never executes a user rule whose actions could run shell/network operations. `synchronizeCmd` covers isolated indexed-folder synchronization, never a user database sync location.', '',
    ]
    if not archived:
        lines.extend(['The full profile adds disposable windows, independently styled RTF documents, a clean text-layer PDF and an OCR PNG. Formatting commands are sent to owned text specifiers and count as passed only when the intended text or style change is observable.', ''])
        if meta.get('target') == 'dt4':
            lines.extend(['DT4 also exercises a MIME attachment fixture, DT4 properties, and attempts record-version commands (excluded under `edition` when global `Versioning` is disabled in user defaults, which the harness never mutates).', ''])
    lines.extend(['## Observed defects (not fixed here)', ''])
    by_key = {r['command']: r for r in rows}
    groups = [
        ('Binary return decoding', ['downloadCmd'], 'The native reply has descriptor type `****` and the exact expected binary payload hash, but `download()` returns `AEDescriptor`, not its annotated `bytes`. This is a wrapper decoding/type-contract defect, not a failed HTTP transfer.'),
        ('Current-sheet command no-ops', ['addRowCmd', 'getCellCmd', 'setCellCmd', 'deleteRowCmd'], 'The isolated sheet is current, has type `tabl`, and both viewer/document report its 1x2 shape. Commands return null and reads/writes do not meet the requested state. A read-only `NSAppleScript` reference under the same helper also returned null for `get cell at column 1 row 1`; this is observed installed-application behavior, not proof of an incorrect pydt4 event code. The suite tries both a dedicated document window and a dedicated viewer without touching the user viewer.'),
        ('Loopback Markdown conversion', ['createMarkdownCmd'], 'The application creates a Markdown record with the correct title/type but stores `<h4>Invalid URL provided</h4>` instead of the served HTML body. Downloading the same loopback HTML succeeds. This is an installed-application/local-URL conversion mismatch; no public-network dependency was introduced to hide it.'),
        ('Cached rendered resource', ['getDataCmd'], 'The loopback server receives the real embedded PNG request and the tab has a complete DOM containing one image, but `get_data` returns a missing-value enum instead of those bytes. Both explicit tab targeting and cacheable response headers are supplied. The report does not attribute this solely to pydt4: the application supplied a missing result; pydt4 additionally exposes that result as `EnumValue(msng)`.'),
    ] if archived else []
    if not archived and meta.get('target') == 'dt4':
        groups = [
            ('Website export not handled', ['exportWebsiteCmd'], 'DEVONthink 4.4.2 returns `-1708 errAEEventNotHandled` for export website, matching the `NSAppleScript` reference.'),
            ('Nested JSON scalars returned as strings', ['downloadJsonCmd'], "DEVONthink 4.4.2 serializes nested JSON numbers and booleans as strings such as `'42'` and `'1'` rather than preserving their types."),
            ('Cached rendered resource', ['getDataCmd'], 'DEVONthink 4.4.2 returns a missing value (`EnumValue(msng)` in pydt4) instead of the cached embedded PNG bytes, even though the loopback server received the image request and WebKit rendered the page containing it.'),
            ('Destination group ignored by convert image', ['convertImageCmd'], 'DEVONthink 4.4.2 converts the PNG into a 1-page PDF inside the isolated database, but `DTOCRConvertCommand` ignores the explicit `to` (`DTto`) group specifier and places the output in the input record\'s parent group, whereas `ocr` (`DTOCRCommand`) honors the identical `DTto` group specifier.'),
        ]
    for title, keys, explanation in groups:
        failed = [key for key in keys if key in by_key and by_key[key]['status'] == 'defect']
        if failed:
            lines.extend([f"### {title}", '', ', '.join(f'`{key}`' for key in failed) + '. ' + explanation, ''])
    other = [r for r in rows if r['status'] == 'defect' and r['command'] not in {key for _, keys, _ in groups for key in keys}]
    for row in other:
        lines.extend([f"### `{row['command']}`", '', cell(row['error']), ''])
    lines.extend([
        'Event arguments/specifiers, native results and errors, assertion actual/expected values, and traceback/case names are retained in `results.json`. The imprinter configuration list records its shape, not user configuration names. Reproduction for each defect is the named `test_*` method in `tests/live_commands.py` via the full suite.', '',
        '## Exclusions and cleanup', '',
        'Each exclusion is justified separately in the matrix. Modal editors lack noninteractive submit/cancel controls. Other exclusions reflect shared state, external side effects, edition restrictions, or an inability to independently observe the requested behavior.', '',
        'Progress show/step/hide events are attempted and hidden again in cleanup. If the live dictionary and WindowServer cannot independently expose the owned indicator/value, and the helper lacks Accessibility/Screen Recording permission, their boolean receipts are NOT counted as meaningful UI coverage. No OS permission prompt, screenshot, unidentified modal dismissal, or user-window automation is used to manufacture it.', '',
        f"Helper cleanup: `{data['helper_cleanup']['cleaned_at']}`; checked `{data['helper_cleanup']['bundle_ids_checked']}` with raw exit codes `{data['helper_cleanup']['reset_exit_codes']}`; outcomes: `{data['helper_cleanup']['identity_outcomes']}`; helper apps remaining: `{data['helper_cleanup']['apps_remaining']}`. App/window/database cleanup errors: `{meta.get('cleanup_errors', [])}`.",
        'Legacy error -10814 (no registered bundle) and absence of a legacy app artifact are recorded as absence, not a successful reset.', '',
        '## Verification and follow-up', '',
        f'`scripts/check_live_matrix.py` proves {len(rows)} unique dictionary keys, valid statuses, actual target events and semantic assertions for passes, exact failures for defects, specific exclusion evidence, source-hash correspondence, and helper/database hygiene. Offline tests are not counted as live command coverage.', '',
    ])
    if archived:
        lines.extend([
            'The archived DT3 run covers only the original shared command inventory. See `FOLLOW_UP.md` for its seven defects and `modal-interruption.json` for the separate incomplete attempt, which supplies no rows or passes to this matrix.', '',
        ])
    lines.extend([
        '## Per-command matrix', '',
        '| Command | Status | Reproducible case / assertion or concrete exclusion |',
        '| --- | --- | --- |',
    ])
    for row in sorted(rows, key=lambda r: r['command']):
        if row['status'] == 'passed':
            proof = row['assertions'][-1]['assertion']
            detail = f"`{row['test']}`: {proof}"
        elif row['status'] == 'defect':
            detail = f"`{row['test']}`: {row['error']}"
        else:
            detail = f"{row['category']}: {row['reason']}"
        lines.append(f"| `{row['command']}` | {row['status']} | {cell(detail)} |")
    lines.extend(['', '## Evidence integrity', '',
        f"Suite SHA-256: `{meta['suite_sha256']}`.",
        f"Full raw results SHA-256: `{data['provenance']['raw_results_sha256']}`.",
        f"Full append-only native-event journal SHA-256: `{data['provenance']['journal_sha256']}`.",
        'Raw database names/paths outside the isolated fixture are redacted in committed metadata; only before/after identity hashes/counts are published. The original raw logs remain ignored beside the generated DB.', ''])
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', nargs='?', type=Path)
    parser.add_argument('--latest', action='store_true')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    run = args.run or Path((ROOT / 'build/latest-command-run.txt').read_text().strip())
    raw = run / 'results.json'
    data = redact(json.loads(raw.read_text()))
    validate(data, require_hygiene=False)
    data['helper_cleanup'] = json.loads((ROOT / 'build/helper-cleanup.json').read_text())
    data['provenance'] = {'raw_results_path': str(raw), 'raw_results_sha256': digest_file(raw),
                          'journal_path': str(run / 'events.jsonl'), 'journal_sha256': digest_file(run / 'events.jsonl')}
    validate(data)
    output = args.output or default_output(data['metadata'])
    report = render(data)
    validate(data, report)
    output.mkdir(parents=True, exist_ok=True)
    (output / 'results.json').write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n')
    (output / 'REPORT.md').write_text(report)
    print(json.dumps(validate(data, report), sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
