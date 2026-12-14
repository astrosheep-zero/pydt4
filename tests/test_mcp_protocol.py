import ast
import base64
import http.client
import json
import os
import select
import subprocess
import sys
import threading
import unittest
from importlib.util import resolve_name
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from pydt4 import TerminologyProfile, __version__
from pydt4.aevent import AEBridge, EnumValue, id_spec, make_apple_event_error, unpack
from pydt4.mcp.context import MCPContext, _is_live_record, resolve_terminology
from pydt4.mcp.http import create_http_server
from pydt4.mcp.protocol import LEGACY_VERSIONS, SUPPORTED_VERSIONS, StatelessDispatcher, ToolRegistry, encode_reply
from pydt4.mcp.schema import (CREATE_BATCH_SCHEMA, TRANSFER_BATCH_SCHEMA, JSON_SCHEMA_DIALECT,
                             NONEMPTY_STRING, NONNEG_INT, RECORD_SUMMARY_SCHEMA, STRING, TRASH_BATCH_SCHEMA,
                             UPDATE_BATCH_SCHEMA, SchemaValidator, ToolAnnotations, ToolDomainError, ToolOutput,
                             ToolSpec, array_schema, object_schema, result_schema)
from pydt4.models import Record, SmartGroup, TagGroup, object_for_spec

VERSION = 'io.modelcontextprotocol/protocolVersion'
CLIENT_CAPS = 'io.modelcontextprotocol/clientCapabilities'
CAPS_ALIAS = 'io.modelcontextprotocol/capabilities'
SERVER = 'io.modelcontextprotocol/serverInfo'
MODERN = SUPPORTED_VERSIONS[0]
ROOT = Path(__file__).resolve().parents[1]
FACTORY = """
from types import SimpleNamespace
from pydt4.mcp import main


def app_factory():
    from pydt4.mcp import protocol
    from pydt4.mcp.schema import STRING, ToolAnnotations, ToolOutput, ToolSpec, object_schema, result_schema

    protocol.default_tools = lambda: (ToolSpec('echo', 'Echo', result_schema(text=STRING), result_schema(text=STRING),
                                               ToolAnnotations('Echo'), lambda ctx, args: ToolOutput(args)),)
    return SimpleNamespace(terminology=SimpleNamespace(name='dt4'))
"""
_MISSING = object()


def request(method, params=None, *, rid=0):
    message = {'jsonrpc': '2.0', 'method': method}
    if params is not None:
        message['params'] = params
    if rid is not _MISSING:
        message['id'] = rid
    return message


def modern(**params):
    return {'_meta': {VERSION: MODERN, CLIENT_CAPS: {}}, **params}


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.ctx = MCPContext(SimpleNamespace(terminology=SimpleNamespace(name='dt4')))
        self.dispatcher = StatelessDispatcher(self.ctx)

    def test_notification_and_strict_id_types(self):
        for rid in (False, True, None, 1.0, {}, []):
            with self.subTest(rid=rid):
                status, reply = self.dispatcher.dispatch(request('ping', rid=rid))
                self.assertEqual((status, reply['id'], reply['error']['code']), (400, None, -32600))
        self.assertEqual(self.dispatcher.dispatch(request('tools/call', [], rid=_MISSING)), (202, None))
        for rid in (0, -1, 'zero', ''):
            self.assertEqual(self.dispatcher.dispatch(request('ping', rid=rid)),
                             (200, {'jsonrpc': '2.0', 'id': rid, 'result': {}}))

    def test_discovery_modern_and_legacy_envelopes(self):
        status, reply = self.dispatcher.dispatch(request('server/discover'))
        self.assertEqual(status, 200)
        self.assertEqual(reply['result'], {
            'resultType': 'complete', 'supportedVersions': list(SUPPORTED_VERSIONS),
            'capabilities': {'tools': {'listChanged': False}}, 'ttlMs': 300000, 'cacheScope': 'private',
            '_meta': {SERVER: {'name': 'pydt4-mcp', 'version': __version__}},
        })
        for p in (*SUPPORTED_VERSIONS, '2024-01-01'):
            status, reply = self.dispatcher.dispatch(request('initialize', {'protocolVersion': p}))
            self.assertEqual(status, 200)
            self.assertEqual(set(reply['result']), {'protocolVersion', 'capabilities', 'serverInfo'})
            self.assertEqual(reply['result']['protocolVersion'], p if p in LEGACY_VERSIONS else LEGACY_VERSIONS[0])
        _, legacy = self.dispatcher.dispatch(request('tools/list'))
        _, stateless = self.dispatcher.dispatch(request('tools/list', modern()))
        self.assertEqual(set(legacy['result']), {'tools'})
        self.assertEqual(stateless['result']['tools'], legacy['result']['tools'])
        self.assertEqual(stateless['result']['ttlMs'], 300000)
        # Clients that serialize omitted tool arguments as null must succeed on zero-arg tools.
        empty_reg = ToolRegistry((ToolSpec('noop', 'No-op.', object_schema({}), result_schema(ok={'type': 'boolean'}),
                                           ToolAnnotations('Noop'), lambda ctx, args: ToolOutput({'ok': True})),))
        null_status, null_reply = StatelessDispatcher(self.dispatcher.context, empty_reg).dispatch(
            request('tools/call', {'name': 'noop', 'arguments': None}))
        self.assertEqual((null_status, null_reply['result']['structuredContent']), (200, {'ok': True}))
        self.assertEqual(stateless['result']['cacheScope'], 'private')
        self.assertEqual(stateless['result']['_meta'], {SERVER: {'name': 'pydt4-mcp', 'version': __version__}})
        self.assertTrue(legacy['result']['tools'])
        self.assertEqual(self.dispatcher.dispatch(request('ping', modern()))[1]['error']['code'], -32601)

    def test_modern_meta_and_unsupported_version(self):
        for capabilities in ({CLIENT_CAPS: {}}, {CAPS_ALIAS: {}}, {CLIENT_CAPS: [], CAPS_ALIAS: {}},
                             {CLIENT_CAPS: {}, CAPS_ALIAS: None}):
            with self.subTest(capabilities=capabilities):
                params = {'_meta': {VERSION: MODERN, **capabilities}}
                status, reply = self.dispatcher.dispatch(request('tools/list', params))
                self.assertEqual(status, 200)
                self.assertEqual(reply['result']['resultType'], 'complete')
        for capabilities in ({}, {CLIENT_CAPS: []}, {CAPS_ALIAS: None}, {CLIENT_CAPS: True, CAPS_ALIAS: []}):
            with self.subTest(capabilities=capabilities):
                params = {'_meta': {VERSION: MODERN, **capabilities}}
                status, reply = self.dispatcher.dispatch(request('tools/list', params))
                self.assertEqual((status, reply['error']['code']), (400, -32602))
        status, reply = self.dispatcher.dispatch(request('tools/call', modern(_meta={VERSION: 'future'})))
        self.assertEqual((status, reply['error']['code']), (400, -32022))
        self.assertEqual(reply['error']['data'], {'requested': 'future', 'supported': list(SUPPORTED_VERSIONS)})

    def test_module_boundaries(self):
        package = 'pydt4.mcp'
        sources = {path.stem: ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
                   for path in (ROOT / 'pydt4' / 'mcp').glob('*.py')}
        tool_modules = {f'{package}.{stem}' for stem in sources if stem.startswith('tools_')}

        def functions(tree):
            return {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}

        schema_builders = {name for name in functions(sources['schema']) if name.endswith('_schema')}
        schema_builders.update(('validation_error', 'resolve_enum'))
        tool_functions = set()
        for stem, tree in sources.items():
            module = f'{package}.{stem}'
            if module in tool_modules:
                names = functions(tree)
                self.assertFalse(names & (schema_builders | tool_functions), stem)
                tool_functions.update(names)
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    origin = resolve_name('.' * node.level + (node.module or ''), package) if node.level else node.module
                    imports = {origin}
                    for alias in node.names:
                        imports.add(f'{origin}.{alias.name}')
                        allowed_private = ((origin, alias.name) == ('pydt4', '__version__') or
                                           (stem == 'tools_doc_ai' and node.level == 1 and node.module is None
                                            and alias.name == '_imaging'))
                        self.assertFalse(alias.name.startswith('_') and not allowed_private,
                                         f'{stem}:{node.lineno} imports {origin}.{alias.name}')
                elif isinstance(node, ast.Import):
                    imports = {alias.name for alias in node.names}
                else:
                    continue
                if module in tool_modules:
                    self.assertFalse(imports & (tool_modules - {module}), f'{stem}:{node.lineno}: {imports}')

    def test_enum_values_prefer_public_names_and_deduplicate_codes(self):
        profile = TerminologyProfile('dt4')
        enumerators = profile.enumerations['CompareType']['Enumerators']
        enumerators['Another spelling'] = enumerators['CompareDefault']
        self.assertEqual(profile.enum_values('CompareType'), ('data comparison', 'tags comparison'))
        for label in ('Another spelling', 'CompareDefault', 'data comparison', 'ptp0'):
            self.assertEqual(profile.resolve_enum('CompareType', label).code, 'ptp0')
        self.assertIn('related', profile.enum_values('SearchCompare'))
        self.assertNotIn('related', TerminologyProfile('dt3').enum_values('SearchCompare'))

    def test_terminology_selection_validates_env_and_explicit_overrides(self):
        key = 'PYDT4_MCP_TERMINOLOGY'
        for env, explicit, selected in (({}, None, None), ({key: 'auto'}, None, None),
                                        ({key: 'dt4'}, None, 'dt4'), ({key: 'dt3'}, None, 'dt3'),
                                        ({key: 'dt4'}, 'dt3', 'dt3'), ({key: 'dt3'}, 'auto', None)):
            with self.subTest(env=env, explicit=explicit), patch.dict(os.environ, env, clear=True):
                self.assertEqual(resolve_terminology(explicit), selected)
        with patch.dict(os.environ, {key: 'invalid'}), self.assertRaisesRegex(ValueError, key):
            resolve_terminology()
        with self.assertRaises(ValueError):
            resolve_terminology('invalid')

    def test_schema_and_terminology_introspection_do_not_import_cocoa(self):
        program = """
import sys
import pydt4.mcp
from pydt4.mcp.schema import enum_schema
assert 'data comparison, tags comparison' in enum_schema('CompareType')['description']
assert not {'pydt4.objc', 'pydt4.aevent', 'pydt4.models'}.intersection(sys.modules)
"""
        proc = subprocess.run([sys.executable, '-c', program], cwd=ROOT, capture_output=True, timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode())

    def test_structured_results_validate_both_schemas_and_map_domain_errors(self):
        calls = []

        def handler(ctx, args):
            calls.append(args['n'])
            if args['n'] == 1:
                raise ToolDomainError('invalid_target', 'Choose a group', details={'expects': 'group'})
            return ToolOutput({'answer': 'bad' if args['n'] == 2 else 42},
                              ((b'image', 'image/png'),))

        schema = result_schema(answer=NONNEG_INT)
        spec = ToolSpec('test', 'Test', result_schema(n=NONNEG_INT), schema, ToolAnnotations('Test'), handler)
        dispatcher = StatelessDispatcher(self.ctx, ToolRegistry([spec]))
        _, listed = dispatcher.dispatch(request('tools/list', modern()))
        self.assertEqual(listed['result']['tools'][0]['outputSchema'], {'$schema': JSON_SCHEMA_DIALECT, **schema})

        def call(n):
            return dispatcher.dispatch(request('tools/call', modern(name='test', arguments={'n': n})))[1]

        bad_arg = call(True)['result']
        self.assertTrue(bad_arg['isError'])
        self.assertNotIn('structuredContent', bad_arg)
        self.assertEqual(json.loads(bad_arg['content'][0]['text'])['error']['code'], 'validation_error')
        self.assertFalse(calls)
        error = call(1)['result']
        self.assertTrue(error['isError'])
        self.assertNotIn('structuredContent', error)
        self.assertEqual(json.loads(error['content'][0]['text']), {
            'error': {'code': 'invalid_target', 'message': 'Choose a group',
                      'retryable': False, 'details': {'expects': 'group'}},
        })
        self.assertEqual(call(2)['error']['code'], -32603)
        result = call(3)['result']
        self.assertFalse(result['isError'])
        self.assertEqual(result['resultType'], 'complete')
        self.assertEqual(result['structuredContent'], {'answer': 42})
        text, image = result['content']
        self.assertEqual(json.loads(text['text']), result['structuredContent'])
        self.assertEqual(image, {'type': 'image', 'mimeType': 'image/png', 'data': 'aW1hZ2U='})

    def test_utf8_result_matches_structured_payload(self):
        spec = ToolSpec('text', 'Text', object_schema({}), result_schema(text=STRING), ToolAnnotations('Text'),
                        lambda ctx, args: ToolOutput({'text': '中文 café 🏷'}))
        dispatcher = StatelessDispatcher(self.ctx, ToolRegistry([spec]))
        status, frame = encode_reply(*dispatcher.dispatch(request('tools/call', modern(name='text'))))
        self.assertEqual(status, 200)
        self.assertIn('中文 café 🏷'.encode(), frame)
        result = json.loads(frame)['result']
        self.assertEqual(json.loads(result['content'][0]['text']), result['structuredContent'])

    def test_reply_encoding_round_trips_lone_surrogates(self):
        spec = ToolSpec('text', 'Text', object_schema({}), result_schema(text=STRING), ToolAnnotations('Text'),
                        lambda ctx, args: ToolOutput({'text': '文\udfff'}))
        dispatcher = StatelessDispatcher(self.ctx, ToolRegistry([spec]))
        message = request('tools/call', modern(name='text'), rid='\ud800')
        status, frame = encode_reply(*dispatcher.dispatch(message))
        self.assertEqual(status, 200)
        self.assertIn(b'\\ud800', frame)
        reply = json.loads(frame)
        self.assertEqual(reply['id'], '\ud800')
        self.assertEqual(json.loads(reply['result']['content'][0]['text']), {'text': '文\udfff'})

    def test_open_fields_reject_non_finite_json(self):
        spec = ToolSpec('test', 'Test', object_schema({}), result_schema(answer={}), ToolAnnotations('Test'),
                        lambda ctx, args: ToolOutput({'answer': [float('nan')]}))
        dispatcher = StatelessDispatcher(self.ctx, ToolRegistry([spec]))
        message = request('tools/call', {'name': 'test'}, rid=8)
        status, frame = encode_reply(*dispatcher.dispatch(message))
        self.assertEqual(status, 500)
        self.assertEqual(json.loads(frame), {'jsonrpc': '2.0', 'id': 8,
                                             'error': {'code': -32603, 'message': 'Invalid tool output'}})

    def test_schema_subset_composes_constraints(self):
        schema = {'type': 'object', 'required': ['v'], 'additionalProperties': False, 'properties': {
            'v': {'type': 'array', 'minItems': 1, 'maxItems': 2, 'items': {'oneOf': [
                {'type': 'number', 'minimum': 1, 'maximum': 2},
                {'type': ['string', 'null'], 'anyOf': [{'const': None}, {
                    'enum': ['ok', 'no', 'too long'], 'minLength': 2, 'maxLength': 2}]},
            ]}},
        }}
        for valid in ({'v': ['ok', None]}, {'v': [1.5]}):
            SchemaValidator.validate(valid, schema)
        for invalid in ({}, {'v': []}, {'v': ['ok', 'no', None]}, {'v': [0]}, {'v': [True]}, {'v': [3]},
                        {'v': ['too long']}, {'v': ['x']}, {'v': [None], 'extra': 1}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                SchemaValidator.validate(invalid, schema)
        with self.assertRaises(ValueError):
            SchemaValidator.validate(1, {'oneOf': [{'type': 'integer'}, {'type': 'number'}]})

    def test_tool_lane_is_process_wide_and_checks_queued_cancellation(self):
        first_started, release, queued, cancel_check, disconnect = (threading.Event() for _ in range(5))
        calls, replies = [], {}

        def handler(ctx, args):
            calls.append(args['id'])
            if args['id'] == 1:
                first_started.set()
                release.wait(5)
            return ToolOutput({})

        spec = ToolSpec('work', '', {}, {}, ToolAnnotations('Test'), handler)
        first = StatelessDispatcher(self.ctx, ToolRegistry([spec]))
        second = StatelessDispatcher(self.ctx, ToolRegistry([spec]))

        def work(dispatcher, number, cancelled):
            if number == 2:
                queued.set()
            replies[number] = dispatcher.dispatch(request('tools/call', {'name': 'work', 'arguments': {'id': number}}),
                                                  cancelled=cancelled)

        def cancelled():
            cancel_check.set()
            return disconnect.is_set()

        thread1 = threading.Thread(target=work, args=(first, 1, lambda: False))
        thread2 = threading.Thread(target=work, args=(second, 2, cancelled))
        thread1.start()
        try:
            self.assertTrue(first_started.wait(5))
            thread2.start()
            self.assertTrue(queued.wait(5))
            self.assertFalse(cancel_check.wait(0.05), 'Second dispatcher entered the tool lane early')
            disconnect.set()
        finally:
            release.set()
            thread1.join(5)
            if thread2.ident is not None:
                thread2.join(5)
        self.assertEqual(calls, [1])
        self.assertEqual(replies[2], (202, None))

    def test_stdio_redirects_actual_fd_before_native_import(self):
        program = FACTORY + """
import importlib.abc, os, sys
assert not {'pydt4.objc', 'pydt4.aevent', 'pydt4.models'}.intersection(sys.modules)
assert not os.path.samestat(os.fstat(1), os.fstat(2))

class Watch(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname == 'pydt4.objc':
            assert fullname not in sys.modules
            assert os.path.samestat(os.fstat(1), os.fstat(2))
            assert sys.stdout is sys.stderr
            os.write(1, b'native startup noise\\n')

sys.meta_path.insert(0, Watch())
factory = app_factory
def app_factory():
    assert 'pydt4.objc' in sys.modules
    os.write(1, b'factory noise\\n')
    return factory()
raise SystemExit(main(['--terminology', 'dt3'], app_factory=app_factory))
"""
        frames = [request('initialize', {'protocolVersion': '2025-06-18'}, rid=1),
                  request('notifications/initialized', rid=_MISSING), request('ping', rid=2),
                  request('server/discover', rid=0), request('tools/list', modern(), rid=3),
                  request('tools/call', modern(name='echo', arguments={'text': '中文'}), rid=4),
                  request('ping', rid=False), []]
        stdin = b''.join(json.dumps(frame).encode() + b'\n' for frame in frames) + b'not json\n\xff\n'
        proc = subprocess.run([sys.executable, '-c', program], cwd=ROOT, input=stdin, capture_output=True, timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode())
        self.assertEqual(proc.stderr, b'native startup noise\nfactory noise\n')
        replies = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual([r['id'] for r in replies], [1, 2, 0, 3, 4, None, None, None, None])
        self.assertEqual(replies[0]['result']['protocolVersion'], '2025-06-18')
        self.assertEqual(replies[1]['result'], {})
        self.assertEqual(replies[2]['result']['resultType'], 'complete')
        self.assertEqual(replies[3]['result']['resultType'], 'complete')
        self.assertIn('中文'.encode(), proc.stdout)
        result = replies[4]['result']
        self.assertEqual(result['structuredContent'], {'text': '中文'})
        self.assertEqual(json.loads(result['content'][0]['text']), result['structuredContent'])
        self.assertEqual([r['error']['code'] for r in replies[5:]], [-32600, -32600, -32700, -32700])


class DTOTests(unittest.TestCase):
    def test_record_summary_schema_covers_the_canonical_default_fields_only(self):
        ctx = MCPContext(SimpleNamespace(terminology=TerminologyProfile('dt4')))
        record = SimpleNamespace(uuid='doc', name='Document')
        dto = ctx.serialize_record(record, fields=['name'], _verified=True)
        self.assertEqual(dto, {'uuid': 'doc', 'name': 'Document'})
        canonical = {'uuid', 'name', 'record_type', 'location', 'tags', 'unread', 'flagged', 'label', 'rating',
                     'creation_date'}
        self.assertEqual(RECORD_SUMMARY_SCHEMA['required'], ['uuid'])
        self.assertEqual(set(RECORD_SUMMARY_SCHEMA['properties']), canonical)
        SchemaValidator.validate(dto, RECORD_SUMMARY_SCHEMA)
        for extra in ({**dto, 'CreationDate': None}, {**dto, 'dpi': None}, {**dto, 'plain_text': 'text'}):
            with self.subTest(extra=set(extra) - set(dto)), self.assertRaises(ValueError):
                SchemaValidator.validate(extra, RECORD_SUMMARY_SCHEMA)

    def test_array_schema_omits_zero_minimum(self):
        self.assertEqual(array_schema(STRING), {'type': 'array', 'items': STRING})
        self.assertEqual(array_schema(STRING, minimum=1), {'type': 'array', 'items': STRING, 'minItems': 1})
        self.assertEqual(array_schema(STRING, maximum=2), {'type': 'array', 'items': STRING, 'maxItems': 2})

    def test_schema_validator_resolves_local_recursive_refs(self):
        schema = {
            '$defs': {
                'Node': {
                    'type': 'object',
                    'properties': {'id': NONEMPTY_STRING, 'children': array_schema({'$ref': '#/$defs/Node'})},
                    'required': ['id', 'children'],
                    'additionalProperties': False,
                },
            },
            'type': 'object',
            'properties': {'root': {'$ref': '#/$defs/Node'}},
            'required': ['root'],
            'additionalProperties': False,
        }
        SchemaValidator.validate({'root': {'id': 'a', 'children': [{'id': 'b', 'children': []}]}}, schema)
        with self.assertRaises(ValueError):
            SchemaValidator.validate({'root': {'id': 'a', 'children': [{'id': '', 'children': []}]}}, schema)
        with self.assertRaises(ValueError):
            SchemaValidator.validate({'x': 1}, {'$ref': '#/$defs/Missing'})
        with self.assertRaises(ValueError):
            SchemaValidator.validate({'x': 1}, {'$ref': 'https://example.test/schema'})

    def test_batch_receipts(self):
        automation_error = dict(code='timeout', message='Timed out', retryable=True, details={'event': 'rv01'})
        automation = dict(mode='auto', status='partial', attempted_calls=1, skipped_dt3_events=[],
                          skipped_over_cap=0, errors=[automation_error])
        created = dict(index=0, uuid=None)
        updated = dict(uuid='doc')
        failed = dict(uuid='other', code='timeout', message='Timed out')
        batch = dict(partial=True, halted_on_timeout=True, automation=automation)
        SchemaValidator.validate(dict(batch, succeeded=[created], failed=[dict(index=1, code='timeout', message='Late')]),
                                 CREATE_BATCH_SCHEMA)
        SchemaValidator.validate(dict(batch, succeeded=[updated], failed=[failed]), UPDATE_BATCH_SCHEMA)
        SchemaValidator.validate(dict(batch, succeeded=[dict(updated, destination_uuid=None)], failed=[failed]),
                                 TRANSFER_BATCH_SCHEMA)
        outcome = dict(uuid='doc', write='aborted_before_trash', automation=automation, error=automation_error)
        SchemaValidator.validate(dict(outcomes=[outcome, dict(outcome, write='committed', error=None)],
                                      failed=[failed], halted_on_timeout=True), TRASH_BATCH_SCHEMA)
        for schema, item in ((CREATE_BATCH_SCHEMA, updated), (UPDATE_BATCH_SCHEMA, created),
                             (TRANSFER_BATCH_SCHEMA, updated)):
            with self.assertRaises(ValueError):
                SchemaValidator.validate(dict(batch, succeeded=[item], failed=[failed]), schema)


class ContextTests(unittest.TestCase):
    def test_native_record_subclasses_use_separate_projection_plans(self):
        for version in ('dt3', 'dt4'):
            with self.subTest(version=version):
                bridge = AEBridge(terminology=TerminologyProfile(version))
                ctx = MCPContext(SimpleNamespace(terminology=bridge.terminology))
                classes = [('DTrc', Record), ('DTsg', SmartGroup), ('DTsx', SmartGroup), ('DTta', TagGroup)]
                records = [object_for_spec(bridge, id_spec(code, i)) for i, (code, _) in enumerate(classes)]
                for rec, (_, cls) in zip(records, classes):
                    self.assertIs(type(rec), cls)
                    self.assertTrue(_is_live_record(rec))
                self.assertFalse(_is_live_record(Record(None, None)))
                self.assertFalse(_is_live_record(SimpleNamespace(_bridge=bridge)))

                replies = [[{'UUID': 'record'}], [{'UUID': 'smart', 'DTqt': 'name:example'},
                                                 {'UUID': 'smart-container'}], [{'UUID': 'tag'}]]
                with patch.object(bridge, 'pipeline', side_effect=replies) as pipeline:
                    rows = ctx._pall_rows(records)
                self.assertEqual([len(call.args[0]) for call in pipeline.call_args_list], [1, 2, 1])
                self.assertEqual([rows[rec]['uuid'] for rec in records], ['record', 'smart', 'smart-container', 'tag'])
                self.assertEqual(rows[records[1]]['search_predicates'], 'name:example')
                for call in pipeline.call_args_list:
                    self.assertTrue(all(unpack(job[2].param('seld')) == EnumValue('pALL') for job in call.args[0]))

    def test_projection_normalizes_missing_and_inapplicable_properties(self):
        ctx = MCPContext(SimpleNamespace(terminology=TerminologyProfile('dt4')))
        missing = EnumValue('msng')
        fields = ['uuid', 'width', 'database_uuid', 'all_document_dates']
        expected = {'uuid': 'doc', 'width': None, 'database_uuid': None, 'all_document_dates': [None]}
        column = ctx._build_record_dto(fields, dict(uuid='doc', width=missing, database=missing,
                                                      all_document_dates=[missing]))
        self.assertEqual(column, expected)

        bridge = AEBridge(terminology=ctx.app.terminology)
        rec = Record(bridge, id_spec('DTrc', 1))
        props = dict(uuid='doc', database=None, all_document_dates=[None])
        with patch.object(bridge, 'get', side_effect=make_apple_event_error(-1728)):
            dto = ctx.serialize_record(rec, fields=fields, _verified=True, _props=props)
        self.assertEqual(dto, expected)
        for code in (-1712, -1743):
            error = make_apple_event_error(code)
            with self.subTest(code=code), patch.object(bridge, 'get', side_effect=error):
                with self.assertRaises(type(error)):
                    ctx.serialize_record(rec, fields=fields, _verified=True, _props=props)

    def test_open_database_privacy_gate_checks_leaf_records_and_parents(self):
        contents, parents, tags, smart = (MagicMock() for _ in range(4))
        tags.whose.return_value = smart.whose.return_value = {'uuid': []}
        db = SimpleNamespace(exclude_from_chat=False, contents=contents, parents=parents,
                             tag_groups=tags, smart_groups=smart)
        ctx = MCPContext(SimpleNamespace(terminology=TerminologyProfile('dt4'), databases=[db]))
        for leaf, group in (([], []), (['leaf'], []), ([], ['group'])):
            with self.subTest(leaf=leaf, group=group):
                contents.reset_mock()
                parents.reset_mock()
                contents.whose.return_value = {'uuid': leaf}
                parents.whose.return_value = {'uuid': group}
                if leaf or group:
                    with self.assertRaises(ToolDomainError) as error:
                        ctx.assert_no_excluded_content_in_open_databases()
                    self.assertEqual(error.exception.code, 'privacy_excluded')
                else:
                    ctx.assert_no_excluded_content_in_open_databases()
                contents.whose.assert_called_once()
                if not leaf:
                    parents.whose.assert_called_once()

        contents.reset_mock()
        db.exclude_from_chat = True
        with self.assertRaisesRegex(ToolDomainError, 'Database is unavailable or excluded'):
            ctx.assert_no_excluded_content_in_open_databases()
        MCPContext(ctx.app, include_excluded=True).assert_no_excluded_content_in_open_databases()
        MCPContext(SimpleNamespace(terminology=TerminologyProfile('dt3'))).assert_no_excluded_content_in_open_databases()
        contents.whose.assert_not_called()


class HTTPTests(unittest.TestCase):
    def exchange(self, method='POST', msg=None, *, headers=None, body=None, path='/mcp'):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        try:
            if body is None and msg is not None:
                body = json.dumps(msg).encode()
            conn.request(method, path, body, headers or {})
            response = conn.getresponse()
            payload = response.read()
            return response.status, response.headers, json.loads(payload) if payload else None
        finally:
            conn.close()

    def setUp(self):
        env = dict(os.environ, MCP_BEARER_TOKEN='test-secret')
        proc = subprocess.Popen([sys.executable, '-c', FACTORY + 'raise SystemExit(main(app_factory=app_factory))',
                                 '--http', '127.0.0.1:0'], cwd=ROOT, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)

        def stop():
            if proc.poll() is None:
                proc.terminate()
            proc.communicate(timeout=5)

        self.addCleanup(stop)
        self.assertTrue(select.select([proc.stderr], [], [], 10)[0], 'HTTP server never reported readiness')
        line = proc.stderr.readline().decode()
        self.assertRegex(line, r'^pydt4-mcp listening on http://127\.0\.0\.1:\d+/mcp\n$')
        self.port = int(line.rsplit(':', 1)[1].split('/')[0])
        self.auth = {'Authorization': 'Bearer test-secret'}

    def test_transport_authorization_legacy_and_notification(self):
        with patch.dict(os.environ, {'MCP_BEARER_TOKEN': ''}), self.assertRaisesRegex(ValueError, 'Non-loopback'):
            create_http_server('0.0.0.0', 0, app_factory=lambda: self.fail('Factory called on refused bind'))
        self.assertEqual(self.exchange(msg=request('ping'))[0], 401)
        self.assertEqual(self.exchange(msg=request('ping'), headers={'Authorization': 'Bearer wrong'})[0], 401)
        for origin in ('https://evil.example', 'http://localhost.evil', 'http://evil@localhost', 'http://[::1]evil'):
            self.assertEqual(self.exchange(msg=request('ping'), headers={**self.auth, 'Origin': origin})[0], 403)
        status, headers, body = self.exchange('GET', headers=self.auth)
        self.assertEqual((status, headers['Allow'], body), (405, 'POST', None))
        status, _, payload = self.exchange(msg=request('initialize', {'protocolVersion': MODERN}),
                                           headers={**self.auth, 'Origin': 'http://localhost:9876'})
        self.assertEqual((status, payload['result']['protocolVersion']), (200, LEGACY_VERSIONS[0]))
        self.assertEqual(self.exchange(msg=request('notifications/initialized', rid=_MISSING),
                                       headers=self.auth)[::2], (202, None))
        self.assertEqual(self.exchange(msg=request('tools/list'), headers=self.auth)[2]['id'], 0)
        status, _, payload = self.exchange(msg=request('tools/list'), headers={**self.auth, 'MCP-Protocol-Version': 'future'})
        self.assertEqual((status, payload['error']['code']), (400, -32022))

    def test_modern_headers_method_status_and_malformed_json(self):
        headers = {**self.auth, 'MCP-Protocol-Version': MODERN}
        args = {'text': '中文'}
        call = request('tools/call', modern(name='echo', arguments=args))
        good = {**headers, 'Mcp-Method': 'tools/call'}
        encoded = base64.b64encode(b'echo').decode()
        for caps, value in [(CLIENT_CAPS, f'=?base64?{encoded}?='), (CLIENT_CAPS, 'echo'),
                            (CAPS_ALIAS, 'base64:' + encoded)]:
            with self.subTest(capabilities_key=caps, mcp_name=value):
                msg = request('tools/call', {'name': 'echo', 'arguments': args, '_meta': {VERSION: MODERN, caps: {}}})
                status, _, payload = self.exchange(msg=msg, headers={**good, 'mCp-NaMe': value})
                self.assertEqual(status, 200)
                result = payload['result']
                self.assertEqual(result['structuredContent'], args)
                self.assertEqual(json.loads(result['content'][0]['text']), result['structuredContent'])
        for bad in [{**self.auth, 'Mcp-Method': 'tools/call', 'Mcp-Name': 'echo'}, headers, good,
                    {**good, 'Mcp-Method': 'tools/list', 'Mcp-Name': 'echo'},
                    {**good, 'Mcp-Name': 'base64:!?$'}, {**good, 'Mcp-Name': '=?base64?*?='},
                    {**good, 'Mcp-Name': 'different-name'},
                    {**good, 'Mcp-Name': 'echo', 'MCP-Protocol-Version': LEGACY_VERSIONS[0]}]:
            with self.subTest(headers=bad):
                status, _, payload = self.exchange(msg=call, headers=bad)
                self.assertEqual((status, payload['error']['code']), (400, -32020))
        for params in ({}, {'_meta': {VERSION: MODERN}},
                       {'_meta': {VERSION: MODERN, CLIENT_CAPS: [], CAPS_ALIAS: False}}):
            status, _, payload = self.exchange(msg=request('tools/list', params), headers={**headers, 'Mcp-Method': 'tools/list'})
            self.assertEqual((status, payload['error']['code']), (400, -32602))
        for method in ('ping', 'unsupported'):
            status, _, payload = self.exchange(msg=request(method, modern()), headers={**headers, 'Mcp-Method': method})
            self.assertEqual((status, payload['error']['code']), (404, -32601))
        for body, code in [(b'broken', -32700), (b'[]', -32600), (b'\xff', -32700), (b'{"id":NaN}', -32700)]:
            status, _, payload = self.exchange(headers=self.auth, body=body)
            self.assertEqual((status, payload['error']['code']), (400, code))
