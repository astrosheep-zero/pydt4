"""Real DEVONthink events, isolated fixtures, and crash-resilient evidence.

Run with scripts/test-live.sh --matrix, never against a user-supplied database.
No injected transport, mock, production patch, or AppleScript is used here.
"""
from __future__ import annotations

import argparse
import ctypes as C
import hashlib
import http.server
import json
import threading
import zipfile
import os
import plistlib
import shutil
import subprocess
import sys
import time
import traceback
import uuid
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from email import policy
from email.message import EmailMessage
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pydt4 import DEVONthink, Database, Record, insertion_loc
from pydt4.aevent import AEDescriptor, EnumValue, AppleEventTimeoutError, AppleEventError, id_spec, uncode
from pydt4.models import DocumentWindow, Reminder, TextStorage, ThinkWindow
from pydt4.objc import cls, send, nsstr, nsdata_to_bytes, bytes_to_nsdata, autorelease_pool, pystr
from live_support import discover, live_slot

MODAL_COMMANDS = {'enterNameCmd', 'enterUserPasswordCmd', 'selectGroupCmd',
                  'displayChatDialogCmd', 'displayDateEditorCmd'}


def describe(value):
    if isinstance(value, (Record, Database)) or hasattr(value, '_spec'):
        return {'class': type(value).__name__, 'specifier_hex': value._spec.data.hex()}
    if isinstance(value, AEDescriptor):
        return {'descriptor_type': uncode(value.type), 'bytes': len(value.data),
                'sha256': hashlib.sha256(value.data).hexdigest()}
    if isinstance(value, bytes):
        return {'bytes': len(value), 'sha256': hashlib.sha256(value).hexdigest(),
                'prefix_hex': value[:32].hex()}
    if isinstance(value, (list, tuple)):
        return [describe(v) for v in value]
    if isinstance(value, set):
        return sorted(describe(v) for v in value)
    if isinstance(value, dict):
        return {str(k): describe(v) for k, v in value.items()}
    if isinstance(value, (Path, datetime, EnumValue)):
        return str(value)
    return value


def make_pdf(text='Pydt4LivePDF', *, highlight=False):
    stream = b'BT /F1 18 Tf 40 150 Td (' + text.encode('ascii') + b') Tj ET'
    page = (b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 220] '
            b'/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R')
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>',
               b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
               page + (b' /Annots [6 0 R]' if highlight else b'') + b' >>',
               b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
               b'<< /Length %d >>\nstream\n' % len(stream) + stream + b'\nendstream']
    if highlight:
        objects.append(b'<< /Type /Annot /Subtype /Highlight /Rect [40 145 300 168] '
                       b'/QuadPoints [40 168 300 168 40 145 300 145] /C [1 1 0] '
                       b'/Contents (ValidationAnnotationMarker) /T (Validation) /P 3 0 R >>')
    pdf = b'%PDF-1.4\n'
    offsets = []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf += b'%d 0 obj\n' % i + obj + b'\nendobj\n'
    size, xref = len(objects) + 1, len(pdf)
    pdf += b'xref\n0 %d\n0000000000 65535 f \n' % size
    pdf += b''.join(b'%010d 00000 n \n' % offset for offset in offsets)
    return pdf + b'trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (size, xref)


def pdf_page_text(data):
    """Read the stored PDF page and annotation text independently of DEVONthink's index."""
    C.CDLL('/System/Library/Frameworks/PDFKit.framework/PDFKit')
    with autorelease_pool():
        doc = send(send(cls('PDFDocument'), 'alloc'), 'initWithData:', bytes_to_nsdata(data),
                   argtypes=(C.c_void_p,))
        if not doc:
            return ''
        try:
            page = send(doc, 'pageAtIndex:', 0, argtypes=(C.c_ulong,))
            text = [pystr(send(page, 'string')) or '']
            annotations = send(page, 'annotations')
            for i in range(send(annotations, 'count', restype=C.c_ulong)):
                annotation = send(annotations, 'objectAtIndex:', i, argtypes=(C.c_ulong,))
                text.append(pystr(send(annotation, 'contents')) or '')
            return '\n'.join(text)
        finally:
            send(doc, 'release', restype=None)


class _Point(C.Structure):
    _fields_ = [('x', C.c_double), ('y', C.c_double)]


class _Size(C.Structure):
    _fields_ = [('width', C.c_double), ('height', C.c_double)]


class _Rect(C.Structure):
    _fields_ = [('origin', _Point), ('size', _Size)]


def make_text_png(text='PYDT4OCR2026'):
    C.CDLL('/System/Library/Frameworks/AppKit.framework/AppKit')
    width, height, ptr, integer = 600, 200, C.c_void_p, C.c_long
    with autorelease_pool():
        rep = send(send(cls('NSBitmapImageRep'), 'alloc'),
                   'initWithBitmapDataPlanes:pixelsWide:pixelsHigh:bitsPerSample:'
                   'samplesPerPixel:hasAlpha:isPlanar:colorSpaceName:bytesPerRow:bitsPerPixel:',
                   None, width, height, 8, 4, True, False, nsstr('NSDeviceRGBColorSpace'), width * 4, 32,
                   argtypes=(ptr, integer, integer, integer, integer, C.c_bool, C.c_bool, ptr, integer, integer))
        graphics = cls('NSGraphicsContext')
        context = send(graphics, 'graphicsContextWithBitmapImageRep:', rep, argtypes=(ptr,))
        send(graphics, 'saveGraphicsState', restype=None)
        try:
            send(graphics, 'setCurrentContext:', context, argtypes=(ptr,), restype=None)
            send(send(cls('NSColor'), 'whiteColor'), 'setFill', restype=None)
            send(cls('NSBezierPath'), 'fillRect:', _Rect(_Point(0, 0), _Size(width, height)),
                 argtypes=(_Rect,), restype=None)
            attrs = send(cls('NSMutableDictionary'), 'dictionary')
            font = send(cls('NSFont'), 'fontWithName:size:', nsstr('Helvetica-Bold'), 48,
                        argtypes=(ptr, C.c_double))
            for key, value in [('NSFont', font), ('NSColor', send(cls('NSColor'), 'blackColor'))]:
                send(attrs, 'setObject:forKey:', value, nsstr(key), argtypes=(ptr, ptr), restype=None)
            attributed = send(send(cls('NSAttributedString'), 'alloc'), 'initWithString:attributes:',
                              nsstr(text), attrs, argtypes=(ptr, ptr))
            try:
                measured = send(attributed, 'size', restype=_Size)
                send(attributed, 'drawAtPoint:', _Point((width - measured.width) / 2, (height - measured.height) / 2),
                     argtypes=(_Point,), restype=None)
            finally:
                send(attributed, 'release', restype=None)
        finally:
            send(graphics, 'restoreGraphicsState', restype=None)
        try:
            data = send(rep, 'representationUsingType:properties:', 4,
                        send(cls('NSDictionary'), 'dictionary'), argtypes=(C.c_ulong, ptr))
            return nsdata_to_bytes(data)
        finally:
            send(rep, 'release', restype=None)


def make_eml():
    message = EmailMessage(policy=policy.SMTP)
    message['From'] = 'Pydt4 Fixture <fixture@example.invalid>'
    message['To'] = 'Validation <validation@example.invalid>'
    message['Subject'] = 'Pydt4 live fixture'
    message['Date'] = 'Sat, 31 Oct 2026 10:00:00 +0000'
    message['Message-ID'] = '<pydt4-fixture-20261031@example.invalid>'
    message.set_content('Pydt4EmailBodyMarker')
    message.add_attachment(b'pydt4-attachment-payload', maintype='text', subtype='plain',
                           filename='attachment-fixture.txt')
    message.set_boundary('pydt4-boundary-20261031')
    return message.as_bytes()


def make_rtf(styles=''):
    return (r'{\rtf1\ansi{\fonttbl{\f0\fswiss Helvetica;}}{\colortbl;\red255\green0\blue0;}'
            r'\f0\fs36\cf1' + styles + r' PydtRich   fixture\par Second paragraph}').encode('ascii')


def font_traits(font):
    manager = send(cls('NSFontManager'), 'sharedFontManager')
    mask = send(manager, 'traitsOfFont:', font, argtypes=(C.c_void_p,), restype=C.c_ulong)
    return {'bold': bool(mask & 2), 'italic': bool(mask & 1)}


def rtf_state(data):
    """Ask Cocoa for actual traits, not byte churn from an RTF serializer."""
    ptr = C.c_void_p
    with autorelease_pool():
        text = send(send(cls('NSAttributedString'), 'alloc'), 'initWithRTF:documentAttributes:',
                    bytes_to_nsdata(data), None, argtypes=(ptr, ptr))
        if not text:
            raise ValueError('Export is not readable as RTF')
        try:
            plain = pystr(send(text, 'string'))
            if not plain:
                return {'text': plain}
            # Every fixture puts its independently styled marker at the start.
            attrs = send(text, 'attributesAtIndex:effectiveRange:', 0, None, argtypes=(C.c_ulong, ptr))
            def attr(key):
                return send(attrs, 'objectForKey:', nsstr(key), argtypes=(ptr,))
            def active_style(key):
                value = attr(key)
                return bool(value and send(value, 'integerValue', restype=C.c_long))
            font = attr('NSFont')
            traits = font_traits(font) if font else {'bold': False, 'italic': False}
            return {'text': plain, **traits, 'strike': active_style('NSStrikethrough'),
                    'underline': active_style('NSUnderline')}
        finally:
            send(text, 'release', restype=None)


class UnobservableUI(Exception):
    """A native event ran, but the requested UI effect could not be observed."""

    def __init__(self, reason, **evidence):
        super().__init__(reason)
        self.evidence = evidence


class DisabledPrerequisite(Exception):
    """A confirmed prerequisite is disabled outside the isolated fixture."""

    def __init__(self, reason, *, category='edition', **evidence):
        super().__init__(reason)
        self.category = category
        self.evidence = evidence


class LiveRun:
    command_subset = None
    suite_kind = 'matrix'

    def __init__(self, only=None, *, target, sample_process=False):
        self.sample_process = sample_process
        self.only = set(only.split(',')) if only else None
        self.run_id = datetime.now().strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:8]
        self.base = ROOT / 'build' / ('command-validation-' + self.run_id)
        self.base.mkdir(parents=True)
        (self.base / 'suite-source.py').write_bytes(Path(__file__).read_bytes())
        self.db_path = self.base / ('Isolated-' + self.run_id + '.dtBase2')
        self.app = DEVONthink(terminology=target, timeout=15)
        self.commands = self.app.terminology.commands
        self.command_keys = set(self.commands if self.command_subset is None else self.command_subset)
        self.rows = {}
        self.events = []
        self.observations = []
        self.assertions = []
        self.active = None
        self.db = None
        self.cleanups = []
        self.unresponsive = False
        self.meta = {'schema': 1, 'run_id': self.run_id,
                     'started': datetime.now().astimezone().isoformat(),
                     'database_path': str(self.db_path), 'timeout_seconds': 15,
                     'transport': 'native AEBridge, entitled ai.pydt4.live-tests helper',
                     'source_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
                     'suite_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                     'helper_executable': sys.executable,
                     'diagnostic_only': sorted(self.only) if self.only else None,
                     'macos': subprocess.check_output(['sw_vers'], text=True).strip()}
        self.meta.update(discover(target))
        self.meta['suite_kind'] = self.suite_kind
        self.meta['dictionary_version'] = self.app.terminology.dictionary_version
        self.journal = self.base / 'events.jsonl'
        self.results_path = self.base / 'results.json'
        (ROOT / 'build' / 'latest-command-run.txt').write_text(str(self.base) + '\n')
        original = self.app._bridge.event

        def observed(event_class, event_id, direct=None, **kwargs):
            entry = {'type': 'event', 'command': self.active, 'class': event_class,
                     'id': event_id, 'direct': describe(direct), 'parameters': describe(kwargs),
                     'started': datetime.now().astimezone().isoformat()}
            self.append(dict(entry, phase='send'))
            started = time.monotonic()
            try:
                value = original(event_class, event_id, direct, **kwargs)
                if (event_class, event_id) == ('DTim', 'ICN1'):
                    entry['result'] = {'type': type(value).__name__, 'count': len(value) if isinstance(value, list) else None,
                                       'all_names_are_text': all(isinstance(v, str) for v in value) if isinstance(value, list) else None}
                else:
                    entry['result'] = describe(value)
                entry['ok'] = True
                return value
            except Exception as exc:
                entry.update(ok=False, error=repr(exc), code=getattr(exc, 'code', None))
                raise
            finally:
                entry['seconds'] = round(time.monotonic() - started, 3)
                self.events.append(entry)
                self.append(dict(entry, phase='reply'))
        self.app._bridge.event = observed
        self.persist()

    def append(self, entry):
        if entry.get('type') in {'sheet_view_state', 'applescript_reference', 'progress_observation',
                                 'text_style_observation', 'save_observation'}:
            self.observations.append(entry)
        with self.journal.open('a') as stream:
            stream.write(json.dumps(entry, ensure_ascii=False, default=str) + '\n')
            stream.flush()
            os.fsync(stream.fileno())

    def persist(self):
        payload = {'metadata': self.meta, 'counts': dict(Counter(r['status'] for r in self.rows.values())),
                   'results': [self.rows[k] for k in sorted(self.rows)],
                   'complete': set(self.rows) == self.command_keys}
        temp = self.results_path.with_suffix('.tmp')
        temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + '\n')
        temp.replace(self.results_path)

    def check(self, condition, message, actual=None, expected=None):
        evidence = {'assertion': message, 'actual': describe(actual), 'expected': describe(expected), 'ok': bool(condition)}
        self.assertions.append(evidence)
        self.append(dict(evidence, type='assertion', command=self.active))
        if not condition:
            raise AssertionError(message + ': actual=' + repr(actual) + ', expected=' + repr(expected))

    def eq(self, actual, expected, message):
        self.check(actual == expected, message, actual, expected)

    def case(self, key, test):
        assert key in self.commands and key not in self.rows, key
        self.active = key
        start = len(self.events)
        self.assertions = []
        self.observations = []
        print('RUN', key, flush=True)
        spec = self.commands[key]
        target = (spec['AppleEventClassCode'], spec['AppleEventCode'])
        row = {'command': key, 'test': test.__name__, 'reproduce': f'scripts/test-live.sh --{self.suite_kind} --target {self.meta["target"]}',
               'event': '/'.join(target)}
        def sent():
            return [e for e in self.events[start:] if (e['class'], e['id']) == target]
        try:
            test()
            assert any(e['ok'] for e in sent()), 'No successful native event for this command'
            assert self.assertions, 'No semantic assertion for this command'
            row['status'] = 'passed'
        except Exception as exc:
            if isinstance(exc, DisabledPrerequisite):
                row.update(status='not_tested', category=exc.category, reason=str(exc), evidence=exc.evidence)
            else:
                row.update(status='defect', error=repr(exc), error_code=getattr(exc, 'code', None), traceback=traceback.format_exc())
                if isinstance(exc, UnobservableUI) and sent():
                    row.update(status='not_tested', category='ui_permission', reason=str(exc),
                               evidence={'permissions': self.meta.get('ui_observation', {}), **exc.evidence})
                if (isinstance(exc, AppleEventError) and exc.code == -4 and 'not supported by this edition' in str(exc)
                        and any(e.get('code') == exc.code for e in sent())):
                    row.update(status='not_tested', category='edition',
                               reason='The native target event returned -4, "AppleScript command not supported by this edition." The isolated fixture does not grant an unavailable feature, and the harness does not change licensing.',
                               evidence={'error': str(exc), 'missing_prerequisite': 'DEVONthink edition supporting this command'})
                if isinstance(exc, AppleEventTimeoutError):
                    self.unresponsive = True
        row['events'] = self.events[start:]
        row['assertions'] = self.assertions
        if self.observations:
            row['observations'] = self.observations
        self.rows[key] = row
        self.append(dict(row, type='result'))
        self.persist()
        print(row['status'].upper(), key, row.get('error', ''), flush=True)
        self.active = None
        return row['status'] == 'passed'

    def skip(self, key, reason, evidence, *, category=None):
        assert key in self.commands and key not in self.rows, key
        if category is None:
            category = ('app_unresponsive' if 'health_event' in evidence else
                        'modal' if key in MODAL_COMMANDS else 'safety')
        assert category in {'safety', 'modal', 'edition', 'ui_permission', 'app_unresponsive'}, category
        self.rows[key] = {'command': key, 'status': 'not_tested', 'category': category, 'reason': reason, 'evidence': evidence}
        self.append(dict(self.rows[key], type='result'))
        self.persist()

    def health(self):
        self.meta['application_preflight'] = {'status': 'skipped', 'reason': 'Process sampling requires --sample-process'}
        if self.sample_process:
            self.sample_application()
        self.persist()
        # Recover only prior interrupted runs from this exact worktree's ignored build.
        # Never match names alone or close a database outside this validation prefix.
        orphans = []
        for database in self.app.databases:
            path = Path(database.path).resolve()
            if path.is_relative_to((ROOT / 'build').resolve()) and path.parent.name.startswith('command-validation-') and path.name.startswith('Isolated-'):
                orphans.append((database.id, str(path)))
        for ident, path in orphans:
            Database(self.app._bridge, id_spec('DTkb', ident)).close()
        self.meta['recovered_prior_isolated_databases'] = [p for _, p in orphans]
        self.meta['initial_databases'] = self.app.databases[['name', 'uuid', 'path']]
        self.meta['initial_window_ids'] = [w._get('ID  ') for w in self.app.think_windows]
        self.meta['initial_workspaces'] = self.app.workspaces
        services = C.CDLL('/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices')
        services.AXIsProcessTrusted.restype = C.c_bool
        cg = C.CDLL('/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics')
        cg.CGPreflightScreenCaptureAccess.restype = C.c_bool
        self.meta['ui_observation'] = {'accessibility_trusted': bool(services.AXIsProcessTrusted()),
                                     'screen_capture_allowed': bool(cg.CGPreflightScreenCaptureAccess()),
                                     'permission_prompt_requested': False}
        self.persist()

    def sample_application(self):
        # Explicit diagnostic: sampling another process may request a developer password.
        pid = str(self.meta['application_pid'])
        sample_path = self.base / 'application-preflight.sample.txt'
        result = subprocess.run(['sample', pid, '1', '1', '-file', str(sample_path)], capture_output=True, text=True, timeout=10)
        text = sample_path.read_text() if sample_path.exists() else ''
        modal = 'NSAlert runModal' in text
        self.meta['application_preflight'] = {'sample_exit_code': result.returncode,
            'modal_detected': modal, 'sample_sha256': hashlib.sha256(text.encode()).hexdigest(),
            'sample_path': str(sample_path), 'pid': int(pid)}
        self.persist()
        if modal:
            self.meta['application_preflight']['modal_stack_excerpt'] = '\n'.join(line for line in text.splitlines() if any(marker in line for marker in ['QLPreviewPanel', 'NSAlert runModal', 'runModalForWindow']))
            raise RuntimeError('DEVONthink is already inside NSAlert.runModal; refusing to dismiss an unidentified modal or send mutation commands. See read-only preflight sample.')

    def create_database(self):
        self.check(not self.db_path.exists(), 'Database path is new', self.db_path)
        created = self.app.create_database(self.db_path)
        self.check(isinstance(created, Database), 'Create returns a usable Database, not a missing-value descriptor', created, 'Database')
        self.db = created
        self.meta['database_uuid'] = self.db.uuid
        self.eq(Path(self.db.path).resolve(), self.db_path.resolve(), 'Created exactly the isolated worktree database')
        self.check(bool(self.db.uuid), 'Created database has UUID', self.db.uuid)
        self.check(self.db_path.is_dir(), 'Database bundle exists on disk', self.db_path)
        self.persist()

    def seed_record(self):
        self.text = self.app.create_record_with({'name': 'Validation orange', 'type': 'txt',
            'plain_text': 'Oranges astronomy telescopes galaxies. Astronomy galaxies galaxies. #validationtag',
            'comment': self.run_id, 'tags': ['validationtag']}, in_=self.db)
        self.eq(self.text.database.uuid, self.db.uuid, 'Created text belongs to isolated database')
        self.check('astronomy' in self.text.plain_text.lower(), 'Text fixture body persisted', self.text.plain_text)

    def cleanup(self):
        if self.unresponsive:
            self.meta['cleanup'] = 'Not sending further events after timeout; any isolated database is retained. Helper cleanup remains explicit after holder coordination.'
            self.persist()
            return
        for cleanup in reversed(self.cleanups):
            try:
                cleanup()
            except Exception as exc:
                self.meta.setdefault('cleanup_errors', []).append(repr(exc))
                self.append({'type': 'cleanup_error', 'error': repr(exc)})
        if self.db is not None:
            try:
                owned_ids = []
                for window in self.app.think_windows:
                    try:
                        ident = window._get('ID  ')
                        if ident not in self.meta.get('initial_window_ids', []) and window.database.uuid == self.meta.get('database_uuid'):
                            owned_ids.append(ident)
                    except AppleEventError:
                        pass  # Web-only windows have no database; tracked explicitly.
                for ident in owned_ids:
                    ThinkWindow(self.app._bridge, id_spec('thwi', ident)).close(saving='no')
                self.db.close()
                self.meta['remaining_databases'] = self.app.databases[['name', 'uuid', 'path']]
                identity = lambda rows: sorted((r['uuid'], r['path']) for r in rows)
                self.meta['database_state_restored'] = identity(self.meta['remaining_databases']) == identity(self.meta['initial_databases'])
                self.meta['cleanup'] = 'Isolated database closed; on-disk evidence retained.'
            except Exception as exc:
                self.meta['cleanup_error'] = repr(exc)
        self.meta['finished'] = datetime.now().astimezone().isoformat()
        self.persist()

    def bootstrap_cases(self):
        # Closing/reopening changes scripting numeric IDs: seed afterwards.
        return [('createDatabaseCmd', self.create_database), ('openDatabaseCmd', self.test_open_database),
                ('createCmd', self.seed_record)]

    def execute(self, probe=False):
        try:
            self.health()
            for key, test in self.bootstrap_cases():
                if not self.case(key, test):
                    raise RuntimeError(f'Isolation bootstrap failed at {key}; no subsequent fixture or command may run')
            if not probe:
                self.run_cases()
        except Exception as exc:
            self.meta['fatal_error'] = repr(exc)
            self.meta['fatal_traceback'] = traceback.format_exc()
            if isinstance(exc, AppleEventTimeoutError):
                self.unresponsive = True
            self.persist()
            raise
        finally:
            self.cleanup()
            print('EVIDENCE', self.base, flush=True)
        return 0 if not self.unresponsive and (probe or self.only is not None or set(self.rows) == self.command_keys) else 1

    @contextmanager
    def extended_timeout(self, seconds=45.0):
        bridge = self.app._bridge
        previous = bridge.timeout
        bridge.timeout = seconds
        try:
            yield
        finally:
            bridge.timeout = previous

    def poll(self, read, predicate, message, seconds=12):
        end = time.monotonic() + seconds
        value = read()
        while not predicate(value) and time.monotonic() < end:
            time.sleep(.25)
            value = read()
        self.check(predicate(value), message, value)
        return value

    def record(self, name, text='', type='txt', **props):
        return self.app.create_record_with(dict(name=name, type=type, plain_text=text, **props), in_=self.db)

    def belongs(self, record):
        self.check(isinstance(record, Record), 'Result is a typed record', record)
        self.eq(record.database.uuid, self.db.uuid, 'Result record is in the isolated DB')
        return record

    def contains_record(self, result, record, message):
        self.check(isinstance(result, list), 'Lookup returned a list', type(result).__name__)
        ids = [r.uuid for r in result]
        self.check(record.uuid in ids, message, ids, record.uuid)

    def setup_files(self):
        self.files = self.base / 'files'
        self.files.mkdir()
        self.html = '''<!doctype html><html><head><title>Validation Orange Title</title>
<link rel="icon" href="/icon.png"><link rel="stylesheet" href="/style.css">
<script src="/fixture.js"></script></head><body><h1>ValidationBodyMarker</h1>
<p>Local deterministic astronomy galaxies document.</p>
<a href="/target.html">Validation Link</a><img src="/icon.png">
<iframe src="/frame.html"></iframe><object data="/object.pdf" type="application/pdf"></object>
</body></html>'''
        self.feed = '''<?xml version="1.0"?><rss version="2.0"><channel>
<title>Validation Feed</title><link>http://127.0.0.1/</link><description>Local feed</description>
<item><title>ValidationFeedItem</title><link>http://127.0.0.1/target.html</link>
<guid>validation-feed-unique</guid><description>ValidationFeedBody</description>
<pubDate>Sat, 31 Oct 2026 10:00:00 GMT</pubDate></item></channel></rss>'''
        pdf = make_pdf('ValidationHighlightMarker', highlight=True)
        self.pdf_path = self.files / 'highlight.pdf'
        self.pdf_path.write_bytes(pdf)
        self.live_pdf_path = self.files / 'text-layer.pdf'
        self.live_pdf_path.write_bytes(make_pdf('Pydt4LivePDF'))
        self.ocr_png_path = self.files / 'ocr.png'
        self.ocr_png_path.write_bytes(make_text_png('PYDT4OCR2026'))
        self.eml_path = self.files / 'attachment.eml'
        self.eml_path.write_bytes(make_eml())
        self.rtf_path = self.files / 'text-storage.rtf'
        self.rtf_path.write_bytes(make_rtf())
        # 1x1 PNG is sufficient as an actual cached resource, not thumbnail content.
        import struct
        import zlib
        def chunk(typ, body):
            return struct.pack('>I', len(body)) + typ + body + struct.pack('>I', zlib.crc32(typ + body))
        png = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 16, 16, 8, 2, 0, 0, 0))
        png += chunk(b'IDAT', zlib.compress((b'\0' + b'\xff\x80\x00' * 16) * 16)) + chunk(b'IEND', b'')
        self.thumbnail_sentinel_path = self.files / 'orange-thumbnail.png'
        self.thumbnail_sentinel_path.write_bytes(png)
        self.resources = {'/index.html': ('text/html', self.html.encode()),
            '/target.html': ('text/html', b'<html><title>Target</title><body>TargetMarker</body></html>'),
            '/frame.html': ('text/html', b'<html><body>FrameMarker</body></html>'),
            '/icon.png': ('image/png', png), '/object.pdf': ('application/pdf', pdf),
            '/style.css': ('text/css', b'body { color: #123456; }'),
            '/fixture.js': ('application/javascript', b'window.validationLoaded = true;'),
            '/payload.bin': ('application/octet-stream', b'ValidationBinary\x00\xff'),
            '/data.json': ('application/json', b'{"marker":"ValidationJSON","number":42,"nested":{"ok":true}}')}
        run = self
        self.request_paths = []
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                typ, body = run.resources.get(self.path, ('text/plain', b'Not found'))
                run.request_paths.append(self.path)
                run.append({'type': 'http_request', 'path': self.path, 'method': 'GET', 'command': run.active})
                self.send_response(200 if self.path in run.resources else 404)
                self.send_header('Content-Type', typ + ('; charset=utf-8' if typ.startswith('text/') else ''))
                self.send_header('Content-Length', str(len(body)))
                self.send_header('Cache-Control', 'public, max-age=3600')
                self.end_headers()
                self.wfile.write(body)
            def log_message(self, *args):
                pass
        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = 'http://127.0.0.1:' + str(self.server.server_port)
        self.feed = self.feed.replace('http://127.0.0.1/', self.url + '/')
        self.resources['/feed.xml'] = ('application/rss+xml', self.feed.encode())
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.meta['loopback_url'] = self.url
        self.cleanups.append(self.server.server_close)
        self.cleanups.append(self.server.shutdown)
        self.persist()

    def not_safe(self):
        # These are source-backed refusals, not missing fixture work.
        normalized = json.loads((ROOT / 'docs/compatibility/dictionaries.json').read_text())
        terms = normalized[self.meta['target']]['commands']
        reasons = {
            'enterNameCmd': 'Always displays the modal name editor. default_answer only pre-fills editable text; there is no noninteractive submit/cancel argument. Invoking it would require a human response. A local DB or file cannot remove the modal.',
            'enterUserPasswordCmd': 'Always displays a modal username/password dialog; no credentials or automatic cancel argument exists. Testing would solicit credentials or strand the app in a modal state. A local service cannot supply the dialog response.',
            'selectGroupCmd': 'Always displays a modal destination-group selector. for_=isolated DB scopes choices, but buttons/name/tags only configure controls; none selects/submits a group without a human response.',
            'addDownloadCmd': 'Adds to the single application download queue, with no destination/database/queue argument and no remove-one-download command. automatic=False still leaves a user-queue entry; a loopback URL does not isolate or make that entry safely removable. Synchronous download/HTML/JSON commands are live-tested instead.',
            'startDownloadsCmd': 'Starts the whole shared download queue; no item/queue/database argument or queue-state getter exists. There may be pre-existing paused user downloads. Loopback fixtures and restoring a stop flag cannot undo unrelated network requests or imported files already started.',
            'stopDownloadsCmd': 'Stops the whole shared download queue with no item/queue/database argument. No API exposes which user transfers were active, so their exact running state cannot be restored. The isolated DB cannot own this application-global queue.',
            'pasteCmd': 'Only consumes the system general clipboard; to_=isolated DB isolates the output but not the input. A private NSPasteboard cannot be supplied. Saving/restoring all current types would still overwrite a concurrent user copy and expose fixture text to clipboard-history agents; using the existing clipboard would import private user content into committed test evidence.',
            'addItemToReadingListCmd': 'Adds to an application-global reading list; no removal command exists and reading_list is read-only. A unique isolated record/loopback URL is possible but leaves its entry after closing the DB. Editing ReadingList.plist while the app owns it would race in-memory user state and is not a safe restoration path.',
            'loadWorkspaceCmd': 'Loads application-wide windows/databases, not an isolated DB. Saving a temporary snapshot cannot restore unsaved editor state, tab history, or concurrent user changes if load closes/rebuilds their windows. Unique save/delete are tested, but there is no load-in-new-session or DB-scoped alternative.',
            'logCmd': 'Appends to the user Window > Log panel with no delete-one-entry command. A unique record/action scopes the entry but cannot remove it. Clearing or rewriting Console.log would destroy/race user log entries; result True alone also would not prove an observable entry without broad UI access.',
            'printCmd': 'Prints a real window or tab to the default printer, or opens a modal print panel. No destination or print-to-file parameter makes printing an isolated fixture safe on the shared machine.',
            'quitCmd': 'Terminates the shared application, closing user windows and databases. Even saving=no cannot preserve the current session, and there is no isolated-process or session-restoration argument.',
            'displayChatDialogCmd': 'Displays an interactive chat dialog in a window or tab with no programmatic submit or cancel parameter. An isolated document does not supply user interaction or contain a subsequent AI request.',
            'displayDateEditorCmd': 'Always opens an interactive date editor and waits for a human-selected date. The dictionary exposes no automatic cancel or noninteractive default-return parameter.',
            'showSearchCmd': 'Changes frontmost main-window search state or creates a main window. There is no database scope or scriptable inverse that restores the original query and scope.',
            'downloadImageForPromptCmd': 'Image generation sends a prompt and optional image to a configured external engine and may incur charges. There is no command-level endpoint override for a loopback test.',
            'getChatCapabilitiesForEngineCmd': 'Model capabilities may be queried from the selected chat provider. Engine/model arguments do not offer an offline model table or a way to substitute a loopback endpoint.',
            'getChatModelsForEngineCmd': 'Model discovery may query the selected provider. The dictionary offers no injectable model table or endpoint override to ensure discovery stays offline.',
            'getChatResponseForMessageCmd': 'A real completion can send supplied records, images or URLs to an external engine and incur charges. Scoping the source to our database does not isolate provider traffic or tool calls.',
            'performChatResearchCmd': 'AI-assisted research can call a configured provider and use external sources including arXiv, PubMed, the web and Wikipedia. Scoping records or selecting sources does not sandbox the provider.',
            'performChatSkillCmd': 'Executes an application-global skill whose configured tools can call external services or write data. The event has no dry-run or sandbox option to keep the effects isolated.',
            'resolveDOIMetadataCmd': 'The command contacts CrossRef, DOI registration agencies or Unpaywall; apply and rename options bound local record mutations only. No loopback resolver can be injected.',
            'resolveBookMetadataCmd': 'Book metadata resolution contacts services such as Google Books, K10plus, DNB or Open Library. Turning off apply and rename does not stop the network request; no endpoint override exists.',
            'downloadPDFFromDOICmd': 'Unpaywall, CrossRef or arXiv lookup downloads a real open-access PDF. An isolated destination limits the record write, not the external request; no local override exists.',
            'searchCrossRefCmd': 'Sends a real CrossRef query. Limit and contact-email parameters only tune that request; no injectable client or loopback endpoint keeps the lookup offline.',
            'summarizeContentsCmd': 'Creates a summary record using the configured AI functionality, which can transmit record contents to a paid or external provider. Neither an offline engine nor a dry-run can be selected via this event.',
            'summarizeTextCmd': 'The configured summarization provider may receive the supplied text or charge for the request. The style option does not select an offline engine, override the endpoint, or suppress execution.',
            'transcribeCmd': 'Uses an application-configured transcription engine and has no engine, offline, or endpoint argument. A local fixture cannot bound provider configuration or traffic; OCR is validated separately.',
            'defineCustomMetadataCmd': 'Adds or enables an application-global custom metadata definition in Settings > Data with no delete-definition command and read-only meta_data_definitions. Editing CustomMetaData.plist while DEVONthink owns it would race in-memory user state and cannot safely undo a live test entry.',
        }
        for key, reason in reasons.items():
            if key not in self.commands:
                continue
            spec = self.commands[key]
            event = spec['AppleEventClassCode'] + spec['AppleEventCode']
            evidence = {'event': event, 'argument_names': list(spec.get('Arguments', {})),
                        'direct_argument': self.app.terminology.direct_arguments.get(key),
                        'terminology': terms.get(key) or terms.get(event) or spec}
            self.skip(key, reason, evidence)

    def scheduled_cases(self):
        cases = [
            ('createLocationCmd', self.test_create_location),
            ('getRecordAtLocationCmd', self.test_location_lookup),
            ('getDatabaseWithIDCmd', self.test_database_id),
            ('getDatabaseWithUUIDCmd', self.test_database_uuid),
            ('getRecordWithIDCmd', self.test_record_id),
            ('getRecordWithUUIDCmd', self.test_record_uuid),
            ('existsCommentCmd', self.test_exists_comment),
            ('lookupCommentCmd', self.test_lookup_comment),
            ('existsLocationCmd', self.test_exists_location),
            ('existsUrlCmd', self.test_exists_url),
            ('lookupUrlCmd', self.test_lookup_url),
            ('importCmd', self.test_import), ('indexCmd', self.test_index),
            ('existsPathCmd', self.test_exists_path), ('lookupPathCmd', self.test_lookup_path),
            ('existsFileCmd', self.test_exists_file), ('lookupFileCmd', self.test_lookup_file),
            ('importTemplateCmd', self.test_template),
            ('getTitleCmd', self.test_title), ('getTextCmd', self.test_text),
            ('getRichTextCmd', self.test_rich_text), ('getLinksCmd', self.test_links),
            ('getImagesCmd', self.test_images), ('getFramesCmd', self.test_frames),
            ('getObjectsCmd', self.test_objects), ('getSheetsAndScriptsCmd', self.test_sheets_scripts),
            ('getFaviconCmd', self.test_favicon), ('getFeedsCmd', self.test_feeds),
            ('convertFeedCmd', self.test_convert_feed),
            ('searchCmd', self.test_search), ('findTagsCmd', self.test_tags),
            ('getWordsCmd', self.test_words), ('getKeywordsCmd', self.test_keywords),
            ('classifyCmd', self.test_classify), ('similarCmd', self.test_similar),
            ('duplicateCmd', self.test_duplicate), ('replicateCmd', self.test_replicate),
            ('moveCmd', self.test_move), ('deleteCmd', self.test_delete),
            ('convertCmd', self.test_convert), ('mergeCmd', self.test_merge),
            ('exportCmd', self.test_export), ('exportTagsCmd', self.test_export_tags),
            ('exportWebsiteCmd', self.test_export_website),
            ('deconsolidateCmd', self.test_deconsolidate), ('consolidateCmd', self.test_consolidate),
            ('synchronizeCmd', self.test_synchronize),
            ('addMetadataCmd', self.test_add_metadata), ('getMetadataCmd', self.test_get_metadata),
            ('performRuleCmd', self.test_rule),
            ('saveWorkspaceCmd', self.test_save_workspace), ('deleteWorkspaceCmd', self.test_delete_workspace),
            ('openWindowCmd', self.test_window), ('openTabCmd', self.test_tab),
            ('addRowCmd', self.test_add_row), ('getCellCmd', self.test_get_cell),
            ('setCellCmd', self.test_set_cell), ('deleteRowCmd', self.test_delete_row),
            ('createThumbnailCmd', self.test_create_thumbnail),
            ('updateThumbnailCmd', self.test_update_thumbnail),
            ('deleteThumbnailCmd', self.test_delete_thumbnail),
            ('summarizeHighlightsCmd', self.test_highlights),
            ('summarizeMentionsCmd', self.test_mentions),
            ('downloadCmd', self.test_download), ('downloadHtmlCmd', self.test_download_html),
            ('downloadJsonCmd', self.test_download_json),
            ('createFormattedNoteCmd', self.test_formatted),
            ('createMarkdownCmd', self.test_markdown), ('createWebDocumentCmd', self.test_web),
            ('refreshRecordCmd', self.test_refresh),
            ('doJavaScriptCmd', self.test_javascript), ('getDataCmd', self.test_cached_data),
            ('createPDFDocumentCmd', self.test_pdf),
            ('showProgressCmd', self.test_show_progress),
            ('stepProgressCmd', self.test_step_progress), ('hideProgressCmd', self.test_hide_progress),
            ('verifyDatabaseCmd', self.test_verify), ('verifyDataIntegrityCmd', self.test_integrity),
            ('optimizeDatabaseCmd', self.test_optimize), ('compressDatabaseCmd', self.test_compress),
            ('closeCmd', self.test_close), ('countCmd', self.test_count), ('makeCmd', self.test_make),
            ('existsCmd', self.test_exists), ('saveCmd', self.test_save),
            ('imprinterConfigurationNamesCmd', self.test_imprinter_names),
            ('imprintConfigurationCmd', self.test_imprint_configuration), ('imprintCmd', self.test_imprint),
            ('convertImageCmd', self.test_convert_image), ('ocrCmd', self.test_ocr),
            ('boldCmd', self.test_bold), ('italicizeCmd', self.test_italicize), ('plainCmd', self.test_plain),
            ('reformatCmd', self.test_reformat), ('scrollToVisibleCmd', self.test_scroll_to_visible),
            ('strikeCmd', self.test_strike), ('unboldCmd', self.test_unbold), ('underlineCmd', self.test_underline),
            ('unitalicizeCmd', self.test_unitalicize), ('unstrikeCmd', self.test_unstrike),
            ('ununderlineCmd', self.test_ununderline),
        ]
        dt4_cases = [
            ('addFrontMatterCmd', self.test_add_front_matter),
            ('addReminderCmd', self.test_add_reminder),
            ('addTagsCmd', self.test_add_tags),
            ('existsRecordWithContentHashCmd', self.test_exists_content_hash),
            ('getFeedItemsCmd', self.test_get_feed_items), ('getFrontMatterCmd', self.test_get_front_matter),
            ('getMetadataOfCmd', self.test_get_metadata_of),
            ('getVersionsCmd', self.test_get_versions), ('importAttachmentsCmd', self.test_import_attachments),
            ('lookupRecordsWithContentHashCmd', self.test_lookup_content_hash), ('markCmd', self.test_mark),
            ('performBatchConfigurationCmd', self.test_batch_configuration),
            ('removeTagsCmd', self.test_remove_tags),
            ('restoreRecordWithCmd', self.test_restore_version), ('saveVersionCmd', self.test_save_version),
            ('updateCmd', self.test_update), ('updateFrontMatterCmd', self.test_update_front_matter),
        ]
        return cases + [(key, test) for key, test in dt4_cases if key in self.commands]

    def run_cases(self):
        self.not_safe()
        cases = self.scheduled_cases()
        planned = Counter(self.rows.keys()) + Counter(key for key, _ in cases)
        assert planned == Counter(self.command_keys), (Counter(self.command_keys) - planned, planned - Counter(self.command_keys))
        if self.db is None:
            raise RuntimeError('Isolation database creation failed; no command may fall back to current DB')
        self.setup_files()
        # Fixture setup is also real Apple Events, journaled separately from command adjudication.
        self.group_a = self.record('Group-A', type='group')
        self.group_b = self.record('Group-B', type='group')
        self.html_record = self.record('ValidationHTML', type='html', source=self.html)
        self.highlight = self.app.import_path(self.pdf_path, to=self.group_a)
        self.index_path = self.files / 'indexed.txt'
        self.index_path.write_text('IndexMarkerOriginal astronomy galaxy\n')
        self.import_file = self.files / 'imported.txt'
        self.import_file.write_text('ImportedMarker astronomy galaxy\n')
        self.comment = self.text.comment
        self.text.url = self.url + '/target.html'
        self.record_url = self.text.url
        self.text_uuid = self.text.uuid
        self.location = '/Validation/Deep/Nested'
        for key, test in cases:
            if self.only is not None and key not in self.only:
                continue
            if self.unresponsive:
                # One bounded liveness check, not a restart or blind continuing mutation.
                try:
                    self.app._bridge.get(self.app.ae_prop('pnam'))
                    self.unresponsive = False
                except AppleEventTimeoutError as exc:
                    self.meta['unresponsive_evidence'] = repr(exc)
                    for pending, _ in cases:
                        if pending not in self.rows:
                            self.skip(pending, 'Not executed: DEVONthink stopped replying to native events after ' + str(self.meta.get('last_timeout_command')) + '; a separate 15s application-name read also timed out. No restart authorized. Partial results retained.', {'health_event': 'core/getd property pnam', 'error': repr(exc)})
                    break
            self.case(key, test)
            if self.unresponsive:
                self.meta['last_timeout_command'] = key
        self.meta['suite_finished'] = datetime.now().astimezone().isoformat()
        self.persist()

    def test_open_database(self):
        # Close and reopen the actual isolated bundle, not just open an already open DB.
        expected = self.db.uuid
        self.db.close()
        self.check(expected not in self.app.databases['uuid'], 'Closed isolated DB before open test')
        self.db = self.app.open_database(self.db_path)
        self.eq(self.db.uuid, expected, 'Reopened database retains exact UUID')
        self.eq(Path(self.db.path), self.db_path, 'Reopened only the isolated path')

    def test_create_location(self):
        group = self.belongs(self.app.create_location(self.location, in_=self.db))
        self.eq(group.name, 'Nested', 'Created deepest group name')
        self.eq(group.location.rstrip('/'), '/Validation/Deep', 'Created complete parent hierarchy')

    def test_location_lookup(self):
        record = self.belongs(self.app.get_record_at(self.location, in_=self.db))
        self.eq(record.name, 'Nested', 'Located exact deepest group')

    def test_database_id(self):
        self.eq(self.app.get_database_with_id(self.db.id).uuid, self.db.uuid, 'DB ID resolves exact UUID')

    def test_database_uuid(self):
        self.eq(self.app.get_database_with_uuid(self.db.uuid).path, self.db.path, 'DB UUID resolves exact path')

    def test_record_id(self):
        self.eq(self.app.get_record_with_id(self.text.id, in_=self.db).uuid, self.text_uuid, 'Record ID resolves exact UUID')

    def test_record_uuid(self):
        self.eq(self.app.get_record_with_uuid(self.text_uuid, in_=self.db).id, self.text.id, 'Record UUID resolves exact ID')

    def test_exists_comment(self):
        self.eq(self.app.exists_comment(self.comment, in_=self.db), True, 'Known comment exists')
        self.eq(self.app.exists_comment('absent-' + self.run_id, in_=self.db), False, 'Missing comment does not exist')

    def test_lookup_comment(self):
        self.contains_record(self.app.lookup_comment(self.comment, in_=self.db), self.text, 'Comment lookup contains seed record')

    def test_exists_location(self):
        self.eq(self.app.exists_location(self.location, in_=self.db), True, 'Created hierarchy exists')
        self.eq(self.app.exists_location('/Absent-' + self.run_id, in_=self.db), False, 'Missing hierarchy does not exist')

    def test_exists_url(self):
        self.eq(self.app.exists_url(self.record_url, in_=self.db), True, 'Exact fixture URL exists')
        self.eq(self.app.exists_url(self.url + '/absent', in_=self.db), False, 'Unassigned fixture URL absent')

    def test_lookup_url(self):
        self.contains_record(self.app.lookup_url(self.record_url, in_=self.db), self.text, 'URL lookup contains fixture record')

    def test_import(self):
        record = self.belongs(self.app.import_path(self.import_file, to=self.group_a))
        self.check('ImportedMarker' in record.plain_text, 'Imported file body preserved', record.plain_text)
        self.eq(record.indexed, False, 'Import creates internal, not indexed record')

    def test_index(self):
        self.indexed = self.belongs(self.app.index_path(self.index_path, to=self.group_a))
        self.eq(self.indexed.indexed, True, 'Index creates external record')
        self.eq(Path(self.indexed.path), self.index_path, 'Indexed path points to fixture file')
        self.check('IndexMarkerOriginal' in self.indexed.plain_text, 'Indexed file content is real')

    def test_exists_path(self):
        self.eq(self.app.exists_path(self.index_path, in_=self.db), True, 'Known indexed path exists')
        self.eq(self.app.exists_path(self.files / 'absent.txt', in_=self.db), False, 'Missing path does not exist')

    def test_lookup_path(self):
        self.contains_record(self.app.lookup_path(self.index_path, in_=self.db), self.indexed, 'Path lookup contains indexed fixture')

    def test_exists_file(self):
        self.eq(self.app.exists_file(self.index_path.name, in_=self.db), True, 'Known last path component exists')
        self.eq(self.app.exists_file('missing-' + self.run_id + '.txt', in_=self.db), False, 'Unknown last path component absent')

    def test_lookup_file(self):
        self.contains_record(self.app.lookup_file(self.index_path.name, in_=self.db), self.indexed, 'Filename lookup contains indexed fixture')

    def test_template(self):
        template = self.files / 'LocalTemplate.txt'
        template.write_text('TemplateMarker reusable local text')
        record = self.belongs(self.app.import_template(template, to=self.group_a))
        self.check('TemplateMarker' in record.plain_text, 'Imported template content preserved', record.plain_text)

    def test_title(self):
        self.eq(self.app.get_title(self.html), 'Validation Orange Title', 'HTML title extracted exactly')

    def test_text(self):
        text = self.app.get_text_of(self.html)
        self.check('ValidationBodyMarker' in text and '<h1>' not in text, 'HTML tags stripped, body retained', text)

    def test_rich_text(self):
        text = self.app.get_rich_text_of('<p>ValidationRichMarker</p>', base_url=self.url)
        self.check('ValidationRichMarker' in text, 'Rich-text conversion retains text', text)

    def test_links(self):
        self.eq(self.app.get_links(self.html, base_url=self.url, containing='Validation Link'), [self.url + '/target.html'], 'Link extracted and resolved')

    def test_images(self):
        self.eq(self.app.get_images(self.html, base_url=self.url), [self.url + '/icon.png'], 'Embedded image URL resolved')

    def test_frames(self):
        self.eq(self.app.get_frames(self.html, base_url=self.url), [self.url + '/frame.html'], 'Frame URL resolved')

    def test_objects(self):
        self.eq(self.app.get_objects(self.html, base_url=self.url), [self.url + '/object.pdf'], 'Object resource URL resolved')

    def test_sheets_scripts(self):
        self.eq(set(self.app.get_sheets_and_scripts(self.html, base_url=self.url)), {self.url + '/style.css', self.url + '/fixture.js'}, 'Stylesheet and script URLs resolved')

    def test_favicon(self):
        self.eq(self.app.get_favicon(self.html, base_url=self.url), self.url + '/icon.png', 'Favicon URL resolved')

    def test_feeds(self):
        items = self.app.get_feeds(self.feed, base_url=self.url)
        self.eq(len(items), 1, 'One RSS item parsed')
        self.eq(items[0]['title'], 'ValidationFeedItem', 'RSS item title decoded')
        self.check('ValidationFeedBody' in str(items[0]), 'RSS description retained', items[0])

    def test_convert_feed(self):
        html = self.app.convert_feed(self.feed, base_url=self.url)
        self.check('ValidationFeedItem' in html and '<' in html, 'RSS converted to HTML with real item', html)

    def test_search(self):
        result = self.poll(lambda: self.app.search('astronomy', in_=self.db), lambda r: self.text_uuid in [x.uuid for x in r], 'Scoped search finds seed record')
        self.check(all(r.database.uuid == self.db.uuid for r in result), 'No unscoped search results')

    def test_tags(self):
        self.contains_record(self.app.find_tags(['validationtag'], in_=self.db), self.text, 'Tag lookup includes tagged seed')
        self.eq(self.app.find_tags(['absent-' + self.run_id], in_=self.db), [], 'Missing tag has no matches')

    def test_words(self):
        words = self.app.get_words(record=self.text, sorting='frequency')
        self.check('galaxies' in [w.lower() for w in words], 'Concordance includes repeated fixture word', words)

    def test_keywords(self):
        words = self.app.get_keywords(record=self.text, hash_tags=True, existing_tags=True)
        self.check(any('validationtag' in w.lower() for w in words), 'Keyword extraction includes fixture hashtag', words)

    def test_classify(self):
        # Tags make Group-A an unambiguous local classification candidate.
        self.group_a.tags = ['validationtag']
        exemplar = self.record('ClassificationExemplar', self.text.plain_text, tags=['validationtag'])
        self.app.move(exemplar, self.group_a)
        proposals = self.app.classify(self.text, in_=self.db, comparison='tags comparison')
        self.check(isinstance(proposals, list), 'Classification returns proposals', proposals)
        self.check(all(r.database.uuid == self.db.uuid for r in proposals), 'Classification proposals remain scoped')
        self.check(any(r.uuid == self.group_a.uuid for r in proposals), 'Tag-matching seeded group is proposed', [r.name for r in proposals])

    def test_similar(self):
        similar = self.record('ComparisonTwin', self.text.plain_text)
        result = self.poll(lambda: self.app.compare(content=self.text.plain_text, to=self.db), lambda r: any(x.uuid == similar.uuid for x in r), 'Similarity includes exact-content twin')
        self.check(all(r.database.uuid == self.db.uuid for r in result), 'Similarity results remain scoped')

    def test_duplicate(self):
        clone = self.belongs(self.app.duplicate(self.text, self.group_b))
        self.check(clone.uuid != self.text_uuid, 'Duplicate has distinct UUID', clone.uuid, self.text_uuid)
        self.eq(clone.plain_text, self.text.plain_text, 'Duplicate preserves body')
        self.check(self.group_b.uuid in [p.uuid for p in clone.parents], 'Duplicate is in destination group')

    def test_replicate(self):
        result = self.app.replicate(self.text, self.group_b)
        self.eq(result.uuid, self.text_uuid, 'Replicate preserves identity')
        self.check(self.group_b.uuid in [p.uuid for p in self.text.parents], 'Replication added target parent')

    def test_move(self):
        source = self.record('MoveFixture', 'MoveMarker')
        result = self.app.move(source, self.group_b)
        self.eq(result.uuid, source.uuid, 'Move preserves identity')
        self.eq([p.uuid for p in result.parents], [self.group_b.uuid], 'Move leaves exactly target parent')

    def test_delete(self):
        source = self.record('DeleteFixture', 'DeleteMarker')
        ident = source.uuid
        self.eq(self.app.delete(source), True, 'Delete reports success')
        self.check(ident not in self.db.contents['uuid'], 'Deleted fixture removed from live database contents', ident)

    def test_convert(self):
        record = self.belongs(self.app.convert(self.html_record, to='simple', in_=self.group_b))
        self.eq(record.type, 'txt', 'HTML converted to plain-text type')
        self.check('ValidationBodyMarker' in record.plain_text, 'Converted record retains HTML body')

    def test_merge(self):
        a = self.record('MergeA', 'MergeMarkerOne', type='rtf')
        b = self.record('MergeB', 'MergeMarkerTwo', type='rtf')
        result = self.belongs(self.app.merge([a, b], in_=self.group_b))
        body = result.plain_text
        self.check('MergeMarkerOne' in body and 'MergeMarkerTwo' in body, 'Merged record contains both inputs', body)

    def test_export(self):
        result = Path(self.app.export(self.text, self.base / 'export'))
        self.check(result.is_file(), 'Export returned existing file path', result)
        self.eq(result.read_text(), self.text.plain_text, 'Exported file equals record text')

    def test_export_tags(self):
        # Export only to our own indexed file, never a production external path.
        self.indexed.tags = ['validationtag']
        self.eq(self.app.export_tags(record=self.indexed), True, 'Finder tag export succeeded')
        raw = subprocess.check_output(['/usr/bin/xattr', '-p', '-x', 'com.apple.metadata:_kMDItemUserTags', str(self.index_path)])
        tags = plistlib.loads(bytes.fromhex(raw.decode()))
        self.check(any(t.split('\n')[0] == 'validationtag' for t in tags), 'Finder xattr contains exported tag', tags)

    def test_export_website(self):
        target = self.base / 'website'
        result = self.app.export_website(record=self.html_record, to=target, index_pages=True)
        files = list(target.rglob('*.html'))
        self.check(bool(files), 'Website export created HTML files', [str(p) for p in files])
        self.check(any('ValidationBodyMarker' in p.read_text(errors='replace') for p in files), 'Exported website retains fixture body', result)

    def test_deconsolidate(self):
        self.external = self.record('ExternalizeMe', 'DeconsolidationMarker')
        target = self.files / 'deconsolidated'
        target.mkdir()
        self.eq(self.app.deconsolidate(self.external, to=target), True, 'Deconsolidation reports success')
        self.eq(self.external.indexed, True, 'Deconsolidation changes record to indexed')
        self.check(Path(self.external.path).is_relative_to(target), 'External path is confined to test directory', self.external.path)
        self.check('DeconsolidationMarker' in Path(self.external.path).read_text(), 'Externalized file retains content')

    def test_consolidate(self):
        # Independent external fixture so this test does not depend on deconsolidation succeeding.
        source = self.files / 'consolidate.txt'
        source.write_text('ConsolidationMarker')
        record = self.app.index_path(source, to=self.group_a)
        self.eq(record.indexed, True, 'Consolidation starts with indexed record')
        self.eq(self.app.consolidate(record), True, 'Consolidation reports success')
        self.eq(record.indexed, False, 'Consolidation changes to internal record')
        self.check(Path(record.path).is_relative_to(self.db_path), 'Consolidated path is inside isolated bundle', record.path)
        self.check('ConsolidationMarker' in record.plain_text, 'Consolidation preserves content')

    def test_synchronize(self):
        folder = self.files / 'sync-folder'
        folder.mkdir()
        (folder / 'before.txt').write_text('SyncBeforeMarker')
        group = self.app.index_path(folder, to=self.group_a)
        (folder / 'after.txt').write_text('SyncAfterMarker')
        self.eq(self.app.synchronize(record=group), True, 'Record-scoped filesystem synchronization succeeds')
        self.poll(lambda: group.children['name'], lambda names: 'after' in names or 'after.txt' in names, 'New file incorporated into indexed group')

    def test_add_metadata(self):
        folder = 'DEVONthink' if self.meta['target'] == 'dt4' else 'DEVONthink 3'
        path = Path.home() / 'Library/Application Support' / folder / 'CustomMetaData.plist'

        def definitions():
            plist = plistlib.loads(path.read_bytes())
            if isinstance(plist, dict):
                return [(k, v.get('title') if isinstance(v, dict) else None,
                         v.get('type') if isinstance(v, dict) else v) for k, v in sorted(plist.items())]
            return [(d.get('identifier'), d.get('title'), d.get('type')) for d in plist]

        before = definitions()
        key = 'mdauthor'
        if not any(identifier == key for identifier, _, _ in before):
            raise RuntimeError('Existing Author metadata definition is required; refusing to create a global definition')
        self.eq(self.app.add_metadata('ValidationAuthor', for_=key, to=self.text), True, 'Set existing metadata key on isolated record')
        self.eq(self.app.get_metadata(for_=key, from_=self.text), 'ValidationAuthor', 'Custom metadata roundtrip matches value')
        self.eq(definitions(), before, 'Global metadata identifiers, titles and types remain unchanged')

    def test_get_metadata(self):
        self.eq(self.app.get_metadata(for_='Nonexistent-' + self.run_id, from_=self.text, default_value='MissingMarker'), 'MissingMarker', 'Missing custom key returns supplied default')
        self.eq(self.app.get_metadata(for_='mdauthor', from_=self.text), 'ValidationAuthor', 'Read existing custom metadata value')

    def test_rule(self):
        # Never select an existing rule: their actions may call shell/network even on our record.
        name = 'NonexistentValidationRule-' + self.run_id
        before = (self.text.name, self.text.plain_text, self.text.comment, self.text.tags)
        result = self.app.perform_rule(name=name, record=self.text)
        self.eq(result, False, 'Nonexistent specifically named rule is rejected')
        self.eq((self.text.name, self.text.plain_text, self.text.comment, self.text.tags), before, 'Rejected rule leaves fixture unchanged')

    def test_save_workspace(self):
        self.workspace = 'Validation-' + self.run_id
        self.check(self.workspace not in self.app.workspaces, 'Workspace name is new')
        self.eq(self.app.save_workspace(self.workspace), True, 'Temporary workspace saved')
        self.check(self.workspace in self.app.workspaces, 'Saved workspace appears in live list')
        self.cleanups.append(lambda: self.app.delete_workspace(self.workspace) if self.workspace in self.app.workspaces else None)

    def test_delete_workspace(self):
        self.eq(self.app.delete_workspace(self.workspace), True, 'Temporary workspace deleted')
        self.check(self.workspace not in self.app.workspaces, 'Deleted workspace no longer appears')
        self.eq(self.app.workspaces, self.meta['initial_workspaces'], 'Original workspace list restored')

    def test_window(self):
        self.sheet = self.app.create_record_with({'name': 'ValidationSheet', 'type': 'sheet', 'columns': ['Fruit', 'Count'], 'cells': [['Orange', '1']]}, in_=self.db)
        self.sheet_window = self.app.open_window(record=self.sheet, force=True)
        self.eq(self.sheet_window.content_record.uuid, self.sheet.uuid, 'New document window displays only fixture sheet')
        self.eq(self.sheet_window.database.uuid, self.db.uuid, 'Sheet window belongs to isolated DB')
        self.sheet_window_id = self.sheet_window._get('ID  ')
        if self.meta['target'] == 'dt4':
            source = self.sheet.sheet_source
            self.check(isinstance(source, str) and all(value in source for value in ('Fruit', 'Orange')),
                       'Sheet source includes the seeded column and cell', source)

    def test_tab(self):
        self.sheet_tab = self.app.open_tab(in_=self.sheet_window, record=self.sheet)
        self.eq(self.sheet_tab.content_record.uuid, self.sheet.uuid, 'New tab displays fixture sheet')
        self.eq(self.sheet_tab.think_window._get('ID  '), self.sheet_window_id, 'New tab belongs to explicitly supplied window')

    def current_sheet(self):
        # DT4 targets a headless record so an open editor cannot shadow record writes.
        if self.app.terminology.direct_arguments.get('getCellCmd') is not None:
            if not hasattr(self, 'sheet_ops'):
                self.sheet_ops = self.app.create_record_with(
                    {'name': 'ValidationSheetOps', 'type': 'sheet', 'columns': ['Fruit', 'Count'],
                     'cells': [['Apple', '1']]}, in_=self.db)
            self.eq(self.sheet_ops.type, 'sheet', 'Explicit target is the isolated headless sheet record')
            return self.sheet_ops, {'target': self.sheet_ops}
        # The dictionary's current-sheet commands use the current viewer, not a
        # standalone document window. Never change a pre-existing user viewer.
        if not hasattr(self, 'sheet_viewer'):
            self.sheet_viewer = self.app.open_window(record=self.db.root, force=True)
        self.sheet_viewer.selection = [self.sheet]
        self.app._bridge.event('misc', 'actv')
        self.app._bridge.set(self.sheet_viewer.ae_prop('pidx'), 1)
        self.eq(self.app.content_record.uuid, self.sheet.uuid, 'Current sheet is proven isolated before current-sheet command')
        self.eq(self.sheet.type, 'sheet', 'Fixture is a real sheet record')
        self.append({'type': 'sheet_view_state', 'viewer_rows': self.sheet_viewer.number_of_rows,
                     'viewer_columns': self.sheet_viewer.number_of_columns, 'document_rows': self.sheet_window.number_of_rows,
                     'document_columns': self.sheet_window.number_of_columns, 'cells': self.sheet.cells})
        self.poll(lambda: self.sheet_viewer.number_of_rows, lambda n: isinstance(n, int) and n > 0, 'Sheet viewer rendered at least one row')
        return self.sheet, {}

    def test_add_row(self):
        sheet, target = self.current_sheet()
        before = sheet.cells
        cells = ['Pear' if target else 'Banana', '2']
        result = self.app.add_row(cells=cells, **target)
        self.eq(sheet.cells, before + [cells], 'Append changes exact sheet cells')
        self.eq(result, True, 'Append row succeeds')

    def applescript_reference(self, source):
        # A read-only differential oracle under the SAME entitled helper identity.
        from pydt4.objc import cls, send, nsstr, pystr
        script = send(send(cls('NSAppleScript'), 'alloc'), 'initWithSource:', nsstr(source), argtypes=(C.c_void_p,))
        error = C.c_void_p()
        try:
            ptr = send(script, 'executeAndReturnError:', C.byref(error), argtypes=(C.c_void_p,))
            if error.value:
                return {'error': pystr(send(error.value, 'description'))}
            if not ptr:
                return {'nil': True}
            from pydt4.aevent import unpack
            return describe(unpack(AEDescriptor(ptr), self.app._bridge))
        finally:
            send(script, 'release', restype=None)

    def test_get_cell(self):
        sheet, target = self.current_sheet()
        if not target:  # Retain the DT3 differential investigation; no DT4 inference.
            self.append({'type': 'applescript_reference', 'command': self.active,
                'source': f'tell application id "{self.app._bridge.bundle_id}" to get cell at column 1 row 1',
                'result': self.applescript_reference(f'tell application id "{self.app._bridge.bundle_id}" to get cell at column 1 row 1')})
        actual = [self.app.get_cell(column=1, row=1, **target),
                  self.app.get_cell(column='Count', row=1, **target)]
        first = 'Apple' if target else 'Orange'
        self.eq(actual, [first, '1'], 'Index and named-column reads return the exact seeded row')
        self.eq(actual, sheet.cells[0], 'Cell reads match the underlying sheet record')

    def test_set_cell(self):
        sheet, target = self.current_sheet()
        result = self.app.set_cell(column=2, row=1, to='7', **target)
        self.eq(sheet.cells[0][1], '7', 'Underlying sheet contains changed cell')
        self.eq(result, True, 'Cell update succeeds')

    def test_delete_row(self):
        sheet, target = self.current_sheet()
        # Independent extra row in case append test failed earlier.
        first = 'Apple' if target else 'Orange'
        sheet.cells = [[first, '7'], ['ZDeleteMe' if target else 'DeleteMe', '9']]
        result = self.app.delete_row(position=2, **target)
        self.eq(sheet.cells, [[first, '7']], 'Only selected row removed')
        self.eq(result, True, 'Delete row succeeds')

    def thumbnail_size(self):
        value = self.highlight.thumbnail
        return len(value.data) if isinstance(value, AEDescriptor) else len(value) if isinstance(value, bytes) else 0

    def test_create_thumbnail(self):
        self.app.delete_thumbnail(of=self.highlight)
        self.eq(self.thumbnail_size(), 0, 'Thumbnail absent before creation')
        self.eq(self.app.create_thumbnail(for_=self.highlight), True, 'Thumbnail task accepted')
        self.poll(self.thumbnail_size, lambda n: n > 0, 'Asynchronous thumbnail actually exists')

    def thumbnail_digest(self):
        value = self.highlight.thumbnail
        data = value.data if isinstance(value, AEDescriptor) else value if isinstance(value, bytes) else b''
        return hashlib.sha256(data).hexdigest() if data else None

    def test_update_thumbnail(self):
        self.poll(self.thumbnail_size, lambda n: n > 0, 'Existing thumbnail precondition')
        original = self.thumbnail_digest()
        # The installed dictionary explicitly accepts a path string; a PNGf
        # descriptor is not a supported NSAppleEvent coercion for this NSObject.
        self.highlight.thumbnail = str(self.thumbnail_sentinel_path)
        sentinel = self.thumbnail_digest()
        self.check(sentinel is not None and sentinel != original, 'Installed distinct orange PNG thumbnail sentinel', sentinel, original)
        self.eq(self.app.update_thumbnail(of=self.highlight), True, 'Update thumbnail task accepted')
        self.poll(self.thumbnail_digest, lambda digest: digest is not None and digest != sentinel, 'Update actually replaces sentinel with regenerated PDF thumbnail')

    def test_delete_thumbnail(self):
        self.poll(self.thumbnail_size, lambda n: n > 0, 'Existing thumbnail precondition')
        self.eq(self.app.delete_thumbnail(of=self.highlight), True, 'Delete thumbnail reports success')
        self.eq(self.thumbnail_size(), 0, 'Thumbnail data removed')

    def test_highlights(self):
        self.eq(self.highlight.page_count, 1, 'PDF fixture has one parsed page')
        self.check('ValidationHighlightMarker' in self.highlight.plain_text, 'PDF fixture has real selectable text')
        result = self.belongs(self.app.summarize_highlights(records=[self.highlight], to='markdown', in_=self.group_b))
        self.check('Validation' in result.plain_text, 'Summary contains PDF highlight/annotation text', result.plain_text)

    def test_mentions(self):
        name = 'MentionTarget' + self.run_id.replace('-', '')
        target = self.record(name, 'Mention target body')
        mention = self.record('MentionSource', 'A reference to [[' + name + ']] and ' + name)
        self.poll(lambda: self.app.search(name, in_=self.db), lambda r: any(x.uuid == mention.uuid for x in r), 'Mention source indexed')
        result = self.belongs(self.app.summarize_mentions(records=[target], to='markdown', in_=self.group_b))
        self.check('MentionSource' in result.plain_text, 'Summary names real mentioning record', result.plain_text)

    def test_download(self):
        self.eq(self.app.download(self.url + '/payload.bin'), self.resources['/payload.bin'][1], 'Binary download preserves NUL and non-UTF8 bytes')

    def test_download_html(self):
        self.eq(self.app.download_html(self.url + '/index.html'), self.html, 'Markup download equals served HTML exactly')
        if self.meta['target'] == 'dt4':
            response = self.app.last_downloaded_response
            self.check(isinstance(response, dict), 'DT4 exposes the downloaded HTTP response as a dictionary', response)
            self.eq(response.get('HTst', response.get('HTTP-Status')), 200, 'Downloaded response carries loopback HTTP 200')
            content_type = response.get('HTct', response.get('Content-Type', ''))
            self.check(str(content_type).startswith('text/html'), 'Downloaded response carries the served HTML content type', content_type)

    def test_download_json(self):
        self.eq(self.app.download_json(self.url + '/data.json'), {'marker': 'ValidationJSON', 'number': 42, 'nested': {'ok': True}}, 'JSON download decodes nested data types')

    def test_formatted(self):
        result = self.belongs(self.app.create_formatted_note(self.url + '/index.html', in_=self.group_b, name='LocalFormatted', source=self.html, readability=False))
        self.eq(result.type, 'formatted note', 'Created formatted-note type')
        self.check('ValidationBodyMarker' in result.plain_text, 'Formatted note retains fixture body')

    def test_markdown(self):
        result = self.belongs(self.app.create_markdown(self.url + '/index.html', in_=self.group_b, name='LocalMarkdown', readability=False))
        self.eq(result.type, 'markdown', 'Created Markdown type')
        body = result.plain_text
        self.check('ValidationBodyMarker' in body, 'Markdown contains converted loopback body', body)

    def test_web(self):
        result = self.belongs(self.app.create_web_document(self.url + '/object.pdf', in_=self.group_b, name='LocalWebPDF'))
        self.eq(result.type, 'PDF document', 'Web PDF resource creates PDF record')
        self.check('ValidationHighlightMarker' in result.plain_text, 'Web resource body matches local PDF')

    def test_refresh(self):
        feed = self.app.create_record_with({'name': 'LocalFeed', 'type': 'feed', 'url': self.url + '/feed.xml'}, in_=self.db)
        self.eq(self.app.refresh_record(record=feed), True, 'Explicit local feed refresh succeeds')
        self.poll(lambda: feed.children['name'], lambda names: any('ValidationFeedItem' in n for n in names), 'Refresh imports the served RSS item')

    def test_javascript(self):
        # Default JavaScript execution is sandboxed in DEVONthink; no global UI required.
        self.eq(self.app.do_javascript("String(19 + 23)"), '42', 'Real JavaScript evaluates arithmetic')

    def test_cached_data(self):
        self.web_window = self.owned_window(self.group_b)
        requests_before = self.request_paths.count('/icon.png')
        self.web_tab = self.app.open_tab(in_=self.web_window, url=self.url + '/index.html')
        self.eq(self.web_tab.think_window.id, self.web_window.id, 'Loopback web tab is routed to the exact owned window')
        self.poll(lambda: self.request_paths.count('/icon.png'), lambda n: n > requests_before, 'WebKit requested real embedded PNG')
        self.poll(lambda: self.web_tab.loading, lambda v: v is False, 'Fixture web tab finished loading')
        self.poll(lambda: self.app.do_javascript('String(document.readyState)', in_=self.web_window), lambda v: v == 'complete', 'DOM finished rendering')
        self.eq(self.app.do_javascript('String(document.images.length)', in_=self.web_window), '1', 'PNG is a real resource in the rendered DOM')
        value = self.app.get_data(self.url + '/icon.png', from_=self.web_tab)
        self.eq(value, self.resources['/icon.png'][1], 'Cached embedded PNG equals real HTTP bytes')

    def test_pdf(self):
        result = self.belongs(self.app.create_pdf_document(self.url + '/target.html', in_=self.group_b, name='LocalRenderedPDF', paginated=True, readability=False, width=640))
        self.eq(result.type, 'PDF document', 'HTML rendered into PDF record')
        self.check(Path(result.path).read_bytes().startswith(b'%PDF'), 'Rendered result is a real PDF file')
        self.check('TargetMarker' in result.plain_text, 'Rendered PDF contains loopback page text')

    def window_ids(self):
        return [w.id for w in self.app.think_windows]

    def owned_window(self, record):
        self.belongs(record)
        before = set(self.window_ids())
        window = self.app.open_window(record=record, force=True)
        self.check(isinstance(window, ThinkWindow), 'Open returns a typed fixture window', window)
        ident = window.id
        self.check(ident not in before, 'Window is new, not a pre-existing user window', ident)
        self.cleanups.append(lambda: window.close(saving='no') if ident in self.window_ids() else None)
        return window

    def fixture_document(self, record):
        window = self.owned_window(record)
        self.check(isinstance(window, DocumentWindow), 'Fixture opens in a dedicated document window', window)
        self.eq(window.content_record.uuid, record.uuid, 'Owned window displays the exact fixture record')
        return window

    def test_close(self):
        window = self.fixture_document(self.text)
        ident = window.id
        self.check(ident in self.window_ids(), 'Fixture window is open before close', ident)
        window.close(saving='no')
        self.poll(self.window_ids, lambda ids: ident not in ids, 'Close removes the exact fixture window')
        self.check(self.db.uuid in self.app.databases['uuid'], 'Closing the fixture window leaves its database open')

    def test_count(self):
        group = self.record('CountGroup', type='group')
        self.eq(self.app.count(group, each='child'), 0, 'New isolated group has no child records')
        for name in ('CountOne', 'CountTwo'):
            self.app.create_record_with({'name': name, 'type': 'txt', 'plain_text': name}, in_=group)
        self.eq(self.app.count(group, each='child'), 2, 'Count reports exactly the two seeded child records')
        count = self.app.count(self.db, each='record')
        self.check(count >= 3, 'Database count includes the group and both records', count, 'at least 3')

    def test_make(self):
        if self.meta['target'] == 'dt3':
            # DT3 maps paragraph to TextStorage rather than DT4's paragraph class.
            name = 'MakeFixture-' + self.run_id
            self.app.make('record', at=self.group_a, with_properties={'name': name, 'type': 'txt'})
            self.eq(self.group_a.children['name'].count(name), 1, 'Make creates exactly one named record inside the isolated group')
            return
        record = self.import_rtf('MakeFixture')
        window = self.fixture_document(record)
        marker = 'MakeParagraphMarker'
        self.app.make('paragraph', at=insertion_loc(window.ae_prop('ctxt')), with_data=marker)
        window.save()
        self.poll(lambda: window.plain_text, lambda text: marker in (text or ''), 'Make inserts the marker into the owned RTF window')
        path = self.stored_record_path(record)
        self.poll(lambda: rtf_state(path.read_bytes())['text'], lambda text: marker in (text or ''),
                  'Saved RTF contains the inserted marker on disk')

    def test_exists(self):
        self.eq(self.app.exists(self.text), True, 'Standard exists finds the isolated text record')
        self.eq(self.app.exists(self.group_a), True, 'Standard exists finds the isolated group')

    def import_rtf(self, name, styles=''):
        path = self.files / (name + '.rtf')
        path.write_bytes(make_rtf(styles))
        return self.belongs(self.app.import_path(path, to=self.group_a))

    def text_storage(self, owner):
        # OETS takes an object specifier, never the materialized value of `get rich text`.
        return TextStorage(self.app._bridge, owner.ae_prop('ctxt'))

    def stored_record_path(self, record):
        path = Path(record.path).resolve()
        self.check(path.is_relative_to(self.db_path.resolve()), 'Stored record bytes are confined to the isolated database', path)
        return path

    def test_save(self):
        self.rtf_record = self.belongs(self.app.import_path(self.rtf_path, to=self.group_a))
        window = self.fixture_document(self.rtf_record)
        storage = self.text_storage(self.rtf_record)
        text = storage.text_content
        self.check(isinstance(text, str) and text.split() == ['PydtRich', 'fixture', 'Second', 'paragraph'],
                   'Record TextStorage reads the two seeded paragraphs', text)
        word = storage.words[0]
        self.eq(word.text_content, 'PydtRich', 'TextStorage word specifier resolves the first fixture word')
        paragraph = storage.paragraphs[1].text_content
        self.eq((paragraph or '').strip(), 'Second paragraph', 'TextStorage resolves the second fixture paragraph')
        self.eq(word.size, 18, 'TextStorage preserves the fixture font size in points')
        self.eq(word.color, [65535, 0, 0], 'TextStorage reads the red RGB fixture color')

        if 'File' in self.commands['saveCmd'].get('Arguments', {}):
            # DT3 has an independent observable effect: creation of a new file.
            saved_file = self.files / 'save-output.rtf'
            self.check(not saved_file.exists(), 'Save destination does not exist before the native event', saved_file)
            self.app.save(window, in_=saved_file)
            self.poll(saved_file.is_file, bool, 'Save creates a new file at the requested path')
            self.eq(rtf_state(saved_file.read_bytes())['text'].split(), text.split(),
                    'The newly saved RTF contains the exact fixture words')
            return

        def snapshot(data):
            return {'rtf': describe(data), 'text': rtf_state(data)['text']}

        path = self.stored_record_path(self.rtf_record)
        initial_disk = path.read_bytes()
        before = snapshot(initial_disk)
        initial_words = before['text'].split()
        self.eq(initial_words, text.split(), 'Stored RTF starts with the unedited fixture words')
        edited = text.replace('PydtRich', 'PydtSaveBufferedMarker', 1)
        editor = self.text_storage(window)
        attempt = {}
        try:
            editor.text_content = edited
            attempt['editor_text'] = editor.text_content
        except AppleEventError as exc:
            # Scope the exclusion to an unsupported editor operand, not transport/Automation failures.
            if exc.code not in {-10006, -1700, -1708, -1719, -1728}:
                raise
            attempt['editor_error'] = {'code': exc.code, 'message': str(exc)}

        before_save_disk = path.read_bytes()  # No editor event between this observation and Save.
        window.save()
        after_save_disk = path.read_bytes()
        deadline = time.monotonic() + 2
        while before_save_disk == after_save_disk == initial_disk and time.monotonic() < deadline:
            time.sleep(.1)
            after_save_disk = path.read_bytes()

        mid, after = map(snapshot, (before_save_disk, after_save_disk))
        evidence = {'before_edit': before, 'before_save': mid, 'after_save': after, 'requested_text': edited, **attempt}
        self.append({'type': 'save_observation', 'command': self.active, **evidence})
        edited_words = edited.split()
        mid_words, after_words = mid['text'].split(), after['text'].split()
        editor_text = attempt.get('editor_text')
        if mid_words == edited_words:
            self.eq(after_words, edited_words, 'Save does not lose the already persisted editor edit')
            raise UnobservableUI('The isolated editor persisted the fixture edit before the native Save event. '
                                 'This target has no save-to-file parameter, so no buffered change remained for '
                                 'Save to flush independently.', **evidence)
        if mid_words == after_words == initial_words and (not isinstance(editor_text, str) or editor_text.split() == initial_words):
            raise UnobservableUI('The isolated editor refused or did not expose a buffered TextStorage change. '
                                 'The native Save event ran, but the stored RTF text never changed and this '
                                 'target has no save-to-file parameter.', **evidence)
        self.eq(before_save_disk, initial_disk, 'The stored RTF bytes are unchanged immediately before Save')
        self.check(after_save_disk != initial_disk, 'Save changes the stored RTF bytes', after['rtf'], before['rtf'])
        self.eq(after_words, edited_words, 'Save flushes the unique editor edit into the stored RTF')

    def export_rtf_state(self, record, directory, target):
        directory.mkdir()
        path = Path(self.app.export(record, directory)).resolve()
        self.check(path.is_relative_to(directory.resolve()), 'RTF export stays in the isolated output directory', path)
        data = path.read_bytes()
        state = {'exported': rtf_state(data), 'rtf': describe(data), 'record_plain_text': record.plain_text}
        for prop in ('text_content', 'font', 'underlined'):
            try:
                state[prop] = getattr(target, prop)
            except AppleEventError as exc:
                if isinstance(exc, AppleEventTimeoutError):
                    raise
                # The exported attributed text remains an independent style oracle.
                state[prop] = {'error': str(exc), 'code': exc.code}
        editor_traits = {}
        if isinstance(state['underlined'], bool):
            editor_traits['underline'] = state['underlined']
        if isinstance(state['font'], str):
            with autorelease_pool():
                font = send(cls('NSFont'), 'fontWithName:size:', nsstr(state['font']), 12,
                            argtypes=(C.c_void_p, C.c_double))
                if font:
                    editor_traits.update(font_traits(font))
        state['editor_traits'] = editor_traits
        return state

    def send_text_command(self, window, target, method):
        # Some editor commands fall back to the frontmost selection. Never allow a user editor there.
        self.eq(window.index, 1, 'The owned editor is frontmost when sending the text command')
        try:
            getattr(target, method)()
        except AppleEventError as exc:
            if (isinstance(exc, AppleEventTimeoutError) or self.meta['ui_observation']['accessibility_trusted']
                    or not any(word in str(exc).lower() for word in ('selection', 'select text', 'selected text'))):
                raise
            return {'code': exc.code, 'error': str(exc)}
        return None

    def test_text_style(self, method, expected=None, styles=''):
        record = self.import_rtf('RTF-' + method, styles)
        window = self.fixture_document(record)
        storage = self.text_storage(window)
        target = storage if method == 'reformat' else storage.words[0]
        before = self.export_rtf_state(record, self.files / (method + '-before'), target)
        baseline = before['exported']
        self.eq(baseline['text'].split(), ['PydtRich', 'fixture', 'Second', 'paragraph'], 'RTF begins with the seeded content')
        for trait, value in (expected or {}).items():
            self.eq(baseline[trait], not value, f'Fixture starts with the opposite {trait} trait')
        rejected = self.send_text_command(window, target, method)
        if rejected is None:
            window.save()  # Commit any editor-only change before exporting the record again.
        after = self.export_rtf_state(record, self.files / (method + '-after'), target)
        evidence = {'before': before, 'after': after, 'selection_refusal': rejected}
        self.append({'type': 'text_style_observation', 'command': self.active, **evidence})
        result = after['exported']
        if result == baseline and all(after[key] == before[key] for key in ('text_content', 'font', 'underlined', 'record_plain_text')):
            raise UnobservableUI(
                f'{method} targeted the owned RTF editor, but its text and observable styles did not change. '
                'The harness cannot exercise an interactive selection without driving the GUI; a native receipt or '
                'selection refusal alone does not verify formatting.', **evidence)
        if expected is None:
            old, new = baseline['text'], result['text']
            if new == old and isinstance(before['text_content'], str) and isinstance(after['text_content'], str):
                old, new = before['text_content'], after['text_content']
            self.check(new != old, 'Reformat changes the observed text layout or case', new, old)
            self.eq(new.casefold().split(), old.casefold().split(), 'Reformat preserves the marker and document words')
        else:
            self.eq(result['text'], baseline['text'], f'{method} preserves the fixture text')
            for trait, value in expected.items():
                editor_change = (before['editor_traits'].get(trait), after['editor_traits'].get(trait))
                self.check(result[trait] == value or editor_change == (not value, value),
                           f'{method} changes the first word’s {trait} trait',
                           {'exported': result[trait], 'editor': editor_change}, value)

    def test_bold(self): self.test_text_style('bold', {'bold': True})
    def test_italicize(self): self.test_text_style('italicize', {'italic': True})
    def test_strike(self): self.test_text_style('strike', {'strike': True})
    def test_underline(self): self.test_text_style('underline', {'underline': True})
    def test_unbold(self): self.test_text_style('unbold', {'bold': False}, r'\b')
    def test_unitalicize(self): self.test_text_style('unitalicize', {'italic': False}, r'\i')
    def test_unstrike(self): self.test_text_style('unstrike', {'strike': False}, r'\strike')
    def test_ununderline(self): self.test_text_style('ununderline', {'underline': False}, r'\ul')
    def test_plain(self):
        self.test_text_style('plain', dict.fromkeys(('bold', 'italic', 'strike', 'underline'), False), r'\b\i\strike\ul')

    def test_reformat(self): self.test_text_style('reformat')

    def test_scroll_to_visible(self):
        record = self.import_rtf('RTF-scroll')
        window = self.fixture_document(record)
        storage = self.text_storage(window)
        rejected = self.send_text_command(window, storage, 'scroll_to_visible')
        raise UnobservableUI('scroll to visible was sent to TextStorage in the owned RTF document window. '
                             'The scripting dictionary exposes no scroll offset or visible range, so a native reply '
                             'cannot prove that the viewport actually moved.', window_id=window.id,
                             target=describe(storage), selection_refusal=rejected)

    def import_pdf(self, name):
        path = self.files / (name + '.pdf')
        shutil.copyfile(self.live_pdf_path, path)
        return self.belongs(self.app.import_path(path, to=self.group_a))

    def pdf_digest(self, record):
        data = self.stored_record_path(record).read_bytes()
        self.check(data.startswith(b'%PDF'), 'Stored file contains real PDF bytes')
        return hashlib.sha256(data).hexdigest()

    def test_imprinter_names(self):
        names = self.app.imprinter_configuration_names()
        self.check(names is None or isinstance(names, list) and all(isinstance(n, str) for n in names),
                   'Installed imprinter configurations are returned as text names or missing', type(names).__name__)

    def test_imprint_configuration(self):
        pdf = self.import_pdf('ImprintConfigFixture')
        before = self.pdf_digest(pdf)
        name = 'NonexistentImprint-' + self.run_id
        self.check(name not in (self.app.imprinter_configuration_names() or []), 'The negative imprint name is not configured')
        self.eq(self.app.imprint_configuration(name, record=pdf, waiting_for_reply=True), False, 'Unknown imprint configuration is rejected')
        self.eq(self.pdf_digest(pdf), before, 'Rejected imprint configuration leaves the PDF unchanged')

    def test_imprint(self):
        pdf = self.import_pdf('ImprintFixture')
        path = self.stored_record_path(pdf)
        stamp = 'Pydt4Imprint'
        before = self.pdf_digest(pdf)
        self.check(stamp not in pdf_page_text(path.read_bytes()), 'The clean PDF does not contain the unique stamp')
        result = self.app.imprint(record=pdf, text=stamp, font='Helvetica', size=24,
                                  position='bottom center', foreground_color=(65535, 0, 0), waiting_for_reply=True)
        self.eq(result, True, 'Imprint reports success')
        self.poll(lambda: pdf_page_text(path.read_bytes()), lambda text: stamp in text,
                  'The stored PDF contains the exact Pydt4Imprint stamp')
        self.check(self.pdf_digest(pdf) != before, 'Imprint modifies the stored PDF bytes')
        self.eq(pdf.page_count, 1, 'Imprint preserves the single-page PDF')

    def check_pdf_result(self, result):
        pdf = self.belongs(result)
        parent_uuids = pdf.parents['uuid']
        expected_uuid = self.group_b.uuid
        self.check(expected_uuid in parent_uuids, 'Result goes to the exact requested fixture group',
                   parent_uuids, [expected_uuid])
        self.eq(pdf.type, 'PDF document', 'Result is a PDF record')
        self.eq(pdf.page_count, 1, 'Result has one parsed page')
        self.pdf_digest(pdf)
        return pdf

    def test_convert_image(self):
        png = self.belongs(self.app.import_path(self.ocr_png_path, to=self.group_a))
        with self.extended_timeout(45.0):
            result = self.app.convert_image(record=png, to=self.group_b, type='PDF document', waiting_for_reply=True)
        self.check_pdf_result(result)

    def test_ocr(self):
        with self.extended_timeout(45.0):
            result = self.app.ocr(file=self.ocr_png_path, to=self.group_b, type='PDF document',
                                  attributes={'title': 'Pydt4OCRMeta'}, waiting_for_reply=True)
        pdf = self.check_pdf_result(result)
        if self.meta['target'] == 'dt4':
            self.poll(lambda: pdf.has_text_layer, lambda value: value is True, 'OCR PDF exposes a searchable text layer')
        self.poll(lambda: pdf.plain_text, lambda text: 'PYDT4OCR2026' in ''.join((text or '').split()),
                  'OCR recognizes the exact marker from the image pixels')

    def test_add_reminder(self):
        record = self.record('ReminderFixture', 'ReminderBody')
        due = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(days=3650)
        reminder = self.app.add_reminder({'schedule': 'OneShotReminder', 'due_date': due, 'alarm': 'NoAlarm'}, to=record)
        self.check(isinstance(reminder, Reminder), 'Reminder command returns the new reminder', reminder)
        self.eq(reminder.due_date, due, 'Reminder has the supplied far-future due date')
        self.eq(reminder.schedule, 'once', 'Reminder is scheduled once')
        self.eq(reminder.alarm, 'no alarm', 'Reminder has no alarm')
        saved = self.poll(lambda: record.reminder, lambda value: isinstance(value, Reminder),
                          'The isolated record exposes the newly installed reminder')
        self.eq(saved.due_date, due, 'Saved reminder has the requested due date')

    def test_exists_content_hash(self):
        record = self.record('HashFixture', 'HashBody-' + self.run_id)
        digest = record.content_hash
        self.check(bool(digest) and set(digest) != {'0'}, 'Fixture has a real nonzero content hash', digest)
        self.eq(self.app.exists_record_with_content_hash(digest, in_=self.db), True, 'Known hash exists in the isolated DB')
        self.eq(self.app.exists_record_with_content_hash('0' * len(digest), in_=self.db), False, 'Unrelated hash does not exist')

    def test_lookup_content_hash(self):
        record = self.record('LookupHashFixture', 'LookupHashBody-' + self.run_id)
        digest = record.content_hash
        self.check(bool(digest) and set(digest) != {'0'}, 'Lookup fixture has a real nonzero content hash', digest)
        self.contains_record(self.app.lookup_records_with_content_hash(digest, in_=self.db), record,
                             'Content hash lookup contains the exact fixture record')
        missing = self.app.lookup_records_with_content_hash('0' * len(digest), in_=self.db)
        self.check(missing in (None, []), 'Unknown content hash returns no records', missing)

    def test_get_feed_items(self):
        items = self.app.get_feed_items(self.feed, base_url=self.url + '/feed.xml')
        self.check(isinstance(items, list) and len(items) == 1, 'Local RSS fixture produces one feed item', items)
        item = items[0]
        self.check(isinstance(item, dict), 'Feed item is a decoded dictionary', item)
        self.eq(item.get('DNti') or item.get('title'), 'ValidationFeedItem', 'Feed item title matches the fixture')
        body = item.get('DNdc') or item.get('description')
        self.check('ValidationFeedBody' in str(body), 'Feed item retains the exact description marker', body)

    def test_get_metadata_of(self):
        meta = self.app.get_metadata_of(self.html, base_url=self.url + '/index.html')
        self.check(isinstance(meta, dict) and 'Validation Orange Title' in meta.values(),
                   'HTML metadata contains the exact title', meta)
        meta = self.app.get_metadata_of(markdown='---\ntitle: Pydt4MetaTitle\n---\n# Body')
        self.check(isinstance(meta, dict) and 'Pydt4MetaTitle' in meta.values(),
                   'Markdown metadata contains the exact front-matter title', meta)

    def test_import_attachments(self):
        email = self.belongs(self.app.import_path(self.eml_path, to=self.group_a))
        self.eq(email.type, 'email', 'MIME fixture imports as an email record')
        self.eq(email.attachment_count, 1, 'Imported message has exactly one attachment')
        attachments = self.app.import_attachments(record=email, to=self.group_b)
        self.check(isinstance(attachments, list) and len(attachments) == 1, 'Import returns exactly one attachment record', attachments)
        attachment = self.belongs(attachments[0])
        self.check(self.group_b.uuid in attachment.parents['uuid'], 'Attachment belongs to the explicit target group')
        self.eq(attachment.plain_text.strip(), 'pydt4-attachment-payload', 'Attachment preserves the decoded MIME payload')

    def test_mark(self):
        pdf = self.import_pdf('MarkFixture')
        before = pdf.annotation_count
        self.eq(self.app.mark(record=pdf, terms=['Pydt4LivePDF'], as_='highlight', color='#FFEB3B',
                              comment='Pydt4MarkComment'), 1, 'Mark highlights exactly one occurrence of the PDF text')
        self.poll(lambda: pdf.annotation_count, lambda count: count == before + 1, 'Mark adds exactly one PDF annotation')
        self.eq(self.app.mark(record=pdf, terms=['Pydt4LivePDF'], as_='highlight'), 0, 'Repeated mark skips the existing highlight')

    def test_batch_configuration(self):
        record = self.record('BatchFixture', 'BatchBody')
        before = (record.name, record.plain_text, record.comment, record.tags)
        # A unique, never-configured name lets us exercise rejection without running user actions.
        result = self.app.perform_batch_configuration('NonexistentBatch-' + self.run_id, record=record)
        self.eq(result, False, 'Unknown batch configuration is rejected')
        self.eq((record.name, record.plain_text, record.comment, record.tags), before, 'Rejected batch leaves fixture unchanged')

    def versioning_pref(self):
        proc = subprocess.run(['defaults', 'read', 'com.devon-technologies.think', 'Versioning'],
                              capture_output=True, text=True)
        return proc.stdout.strip() if proc.returncode == 0 else None

    def save_fixture_version(self, record):
        version = self.app.save_version(record=record)
        if version is None and (pref := self.versioning_pref()) in {'0', 'false', 'NO'}:
            raise DisabledPrerequisite(
                'com.devon-technologies.think Versioning is disabled (0) in macOS user defaults. '
                'The native save version command returned None, and the suite never mutates global user preferences.',
                defaults_domain='com.devon-technologies.think', Versioning=pref,
                db_versioning=self.db.versioning, save_version_result=None)
        self.check(isinstance(version, Record), 'Version save returns a typed record', version)
        return version

    def test_get_versions(self):
        record = self.record('ListVersionsFixture', 'VersionOriginal')
        before = self.app.get_versions(record=record)
        saved = self.save_fixture_version(record)
        self.check(before is None or isinstance(before, list), 'Initial version listing is a list or missing', before)
        self.contains_record(self.app.get_versions(record=record), saved, 'Version listing includes the exact saved version')

    def test_save_version(self):
        record = self.record('SaveVersionFixture', 'SaveVersionBody')
        before = self.app.get_versions(record=record) or []
        saved = self.save_fixture_version(record)
        after = self.app.get_versions(record=record) or []
        self.eq(len(after), len(before) + 1, 'Saving grows version history by exactly one')
        self.contains_record(after, saved, 'History contains the newly saved version')

    def test_restore_version(self):
        record = self.record('RestoreFixture', 'RestoreOriginal')
        saved = self.save_fixture_version(record)
        self.eq(self.app.update(record=record, text='RestoreChanged', mode='replacing'), True, 'Fixture update succeeds before restore')
        self.eq(record.plain_text, 'RestoreChanged', 'Fixture really differs from the saved version before restore')
        self.eq(self.app.restore_record_with(version=saved), True, 'Version restoration reports success')
        self.poll(lambda: record.plain_text, lambda text: text == 'RestoreOriginal', 'Restore replaces the changed body with the original')

    def test_update(self):
        record = self.record('UpdateFixture', 'UpdateOriginal')
        self.eq(self.app.update(record=record, text=' Appended', mode='appending'), True, 'Append update reports success')
        body = record.plain_text
        self.check(body.startswith('UpdateOriginal') and body.endswith('Appended'), 'Append preserves original prefix and adds new suffix', body)
        self.eq(self.app.update(record=record, text='UpdateReplaced', mode='replacing'), True, 'Replacement update reports success')
        self.eq(record.plain_text, 'UpdateReplaced', 'Replacement update leaves the exact new body')
        record.exclude_from_chat = True
        self.eq(record.exclude_from_chat, True, 'Isolated record opts out of chat')
        record.exclude_from_chat = False
        self.eq(record.exclude_from_chat, False, 'Chat opt-out clears on the isolated record')
        record.latitude = 37.3317
        record.longitude = -122.0301
        latitude, longitude = record.latitude, record.longitude
        self.check(abs(latitude - 37.3317) <= 1e-4, 'Latitude round-trips on the isolated record', latitude, 37.3317)
        self.check(abs(longitude - (-122.0301)) <= 1e-4, 'Longitude round-trips on the isolated record', longitude, -122.0301)
        geolocation = record.geolocation
        self.check(geolocation is None or isinstance(geolocation, str), 'Reverse-geocoded location is text or missing', geolocation)
        markdown = self.record('MarkdownSourceFixture', type='markdown')
        source = '# Pydt4 Markdown\n\n**source marker**'
        self.eq(self.app.update(record=markdown, text=source, mode='replacing'), True, 'Markdown fixture source update succeeds')
        self.eq((markdown.markdown_source or '').strip(), source, 'Markdown source preserves the literal markup')

    def test_add_tags(self):
        target = self.record('AddTagsFixture', 'Tagging body')
        self.eq(self.app.add_tags(['AlphaTag', 'BetaTag'], to=target), True, 'Adding fresh tags reports change')
        self.check({'AlphaTag', 'BetaTag'} <= set(target.tags or []), 'Added tags appear on isolated record', target.tags)

    def test_remove_tags(self):
        target = self.record('RemoveTagsFixture', 'Tagging body')
        target.tags = ['KeepTag', 'DropTag']
        self.eq(self.app.remove_tags(['DropTag'], from_=target), True, 'Removing existing tag reports change')
        self.eq(target.tags, ['KeepTag'], 'Only the targeted tag was removed')

    def test_add_front_matter(self):
        md = self.record('FrontMatterAdd', type='markdown', plain_text='---\nstatus: draft\n---\n\nBody\n')
        self.eq(self.app.add_front_matter('published', for_='status', to=md), True, 'Front matter key update succeeds')
        self.eq((md.front_matter or {}).get('status'), 'published', 'Record front_matter reflects added value')

    def test_get_front_matter(self):
        md = self.record('FrontMatterGet', type='markdown', plain_text='---\nstage: review\n---\n\nBody\n')
        self.eq(self.app.get_front_matter(for_='stage', from_=md), 'review', 'Existing front matter value is returned')
        self.eq(self.app.get_front_matter(for_='missing', from_=md, default_value='fallback'), 'fallback',
                'Default value is returned when front matter key is absent')

    def test_update_front_matter(self):
        md = self.record('FrontMatterUpdate', type='markdown', plain_text='---\nstatus: draft\nkeep: yes\n---\n\nBody\n')
        self.eq(self.app.update_front_matter(record=md, values={'status': 'done', 'keep': None}), True,
                'Batch front matter update reports change')
        fm = md.front_matter or {}
        self.check(fm.get('status') == 'done' and 'keep' not in fm, 'Front matter updates and removals apply in place', fm)

    def standard_window_names(self):
        return [w._get('pnam') for w in self.app.ae_elements('cwin', ThinkWindow)]

    def cg_windows(self):
        # WindowServer geometry/identity is readable without asking for Screen
        # Recording or Accessibility permission; never capture user pixels.
        from pydt4.objc import send, nsstr, pystr
        cg = C.CDLL('/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics')
        cf = C.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
        cg.CGWindowListCopyWindowInfo.argtypes = [C.c_uint32, C.c_uint32]
        cg.CGWindowListCopyWindowInfo.restype = C.c_void_p
        cf.CFRelease.argtypes = [C.c_void_p]
        cf.CFRelease.restype = None
        pid = self.meta['application_pid']
        array = cg.CGWindowListCopyWindowInfo(1, 0)
        rows = []
        try:
            count = send(array, 'count', restype=C.c_ulong)
            for i in range(count):
                item = send(array, 'objectAtIndex:', i, argtypes=(C.c_ulong,))
                def number(key):
                    ptr = send(item, 'objectForKey:', nsstr(key), argtypes=(C.c_void_p,))
                    return send(ptr, 'longLongValue', restype=C.c_longlong) if ptr else None
                if number('kCGWindowOwnerPID') == pid:
                    name = send(item, 'objectForKey:', nsstr('kCGWindowName'), argtypes=(C.c_void_p,))
                    rows.append({'id': number('kCGWindowNumber'), 'layer': number('kCGWindowLayer'),
                                 'name': pystr(name) if name else None})
        finally:
            if array:
                cf.CFRelease(array)
        return rows

    def test_show_progress(self):
        self.progress_title = 'ValidationProgress-' + self.run_id
        self.progress_before = self.cg_windows()
        self.progress_ids = set()
        self.eq(self.app.show_progress(self.progress_title, steps=2, cancel_btn=False), True, 'Progress show reports success')
        self.cleanups.append(self.app.hide_progress)
        before_ids = {w['id'] for w in self.progress_before}
        end = time.monotonic() + 2
        while time.monotonic() < end:
            windows = self.cg_windows()
            self.progress_ids = {w['id'] for w in windows} - before_ids
            if self.progress_ids:
                break
            time.sleep(.1)
        self.append({'type': 'progress_observation', 'before': self.progress_before, 'after': windows,
                     'scriptable_window_names': self.standard_window_names(), 'permissions': self.meta['ui_observation']})
        if not self.progress_ids:
            raise UnobservableUI('show_progress was sent and returned True, but no separately observable owned progress panel appeared in WindowServer or the scriptable window collection. The indicator may be an in-window view; the helper has neither Accessibility nor Screen Recording permission (see evidence), and the dictionary exposes no visible/title/value property. Cannot assert actual indicator presentation without requesting extra human OS permission; no production UI was automated or screens captured.')
        self.check(bool(self.progress_ids), 'Show creates an independently observable owned progress panel', sorted(self.progress_ids))

    def test_step_progress(self):
        self.eq(self.app.step_progress('ValidationStepMarker'), True, 'Progress step accepted')
        self.eq(self.app.cancelled_progress, False, 'Uncancelable owned progress is not cancelled')
        windows = self.cg_windows()
        if not self.progress_ids:
            raise UnobservableUI('step_progress was sent and returned True with cancelled_progress=False, but the dictionary exposes no step/value/title getter and no owned panel was independently observable after show_progress. Accessibility and Screen Recording are not granted to the helper. Local fixtures cannot expose the indicator step value, and a boolean receipt alone is not counted as meaningful live coverage.')
        self.check(bool(self.progress_ids & {w['id'] for w in windows}), 'Owned progress panel remains visible after explicit step', windows)

    def test_hide_progress(self):
        self.eq(self.app.hide_progress(), True, 'Hide progress succeeds')
        if not self.progress_ids:
            raise UnobservableUI('hide_progress was sent in cleanup and returned True, but no owned visible indicator could be established first. The dictionary has no visible-state getter and the helper lacks Accessibility/Screen Recording permission. An absence-of-window check would pass even for a no-op, so this is explicitly not claimed as tested hiding behavior.')
        self.poll(self.cg_windows, lambda rows: not (self.progress_ids & {w['id'] for w in rows}), 'Hide removes the exact owned progress panel')

    def test_verify(self):
        self.eq(self.app.verify_database(self.db), 0, 'Fresh isolated DB has zero structural errors')
        self.eq(self.db.uuid, self.meta['database_uuid'], 'Verify preserved DB identity')

    def test_integrity(self):
        self.eq(self.app.verify_data_integrity(database=self.db), 0, 'Fresh isolated DB has zero invalid file hashes')

    def test_optimize(self):
        before = set(self.db.contents['uuid'])
        self.eq(self.app.optimize_database(self.db), True, 'Isolated DB optimization succeeds')
        self.eq(set(self.db.contents['uuid']), before, 'Optimization preserves every document identity')
        self.eq(self.text.plain_text.split()[0], 'Oranges', 'Optimized database retains record content')

    def test_compress(self):
        target = self.base / 'isolated-backup.zip'
        self.eq(self.app.compress_database(self.db, target), True, 'Isolated database compression succeeds')
        self.check(target.is_file(), 'Compression created real ZIP archive', target)
        with zipfile.ZipFile(target) as archive:
            self.eq(archive.testzip(), None, 'All ZIP member CRCs validate')
            self.check(any('Files' in n for n in archive.namelist()), 'Archive contains database file data', len(archive.namelist()))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--matrix', action='store_true')
    parser.add_argument('--probe', action='store_true')
    parser.add_argument('--only', help='Comma-separated command keys for diagnostic partial runs, never a complete matrix')
    parser.add_argument('--sample-process', action='store_true', help='Diagnose pre-existing modals by sampling DEVONthink; may request a developer password')
    parser.add_argument('--target', choices=['dt3', 'dt4'], required=True)
    options = parser.parse_args()
    with live_slot():
        sys.exit(LiveRun(only=options.only, target=options.target, sample_process=options.sample_process).execute(probe=options.probe))
