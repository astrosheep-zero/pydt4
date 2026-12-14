"""Build and run the shipped MCP server without a checkout import or a live DEVONthink app."""

import base64
import hashlib
import http.client
import json
import os
import pickle
import re
import select
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing, contextmanager
from email.parser import BytesParser
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
MODERN = '2026-07-28'
LEGACY = ('2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05')
VERSION = 'io.modelcontextprotocol/protocolVersion'
CLIENT_CAPS = 'io.modelcontextprotocol/clientCapabilities'
SERVER_INFO = 'io.modelcontextprotocol/serverInfo'
_HINT_NAMES = ('readOnlyHint', 'destructiveHint', 'idempotentHint', 'openWorldHint')
_HINT_GROUPS = {
    (False, False, False, False): '''
        dt_create_record dt_import_file dt_import_attachments dt_copy_records dt_merge_records
        dt_summarize_highlights dt_ocr dt_convert_record dt_add_to_reading_list dt_open_in_ui
    ''',
    (False, False, False, True): '''
        dt_capture_url dt_ai_summarize dt_download_pdf_from_doi
    ''',
    (False, False, True, False): '''
        dt_create_group_path
    ''',
    (False, True, False, False): '''
        dt_update_records dt_set_tags dt_move_records dt_update_content dt_set_custom_metadata
        dt_set_front_matter dt_set_reminder dt_trash_records dt_export_records dt_edit_sheet
        dt_mark_record dt_imprint_pdf dt_manage_version dt_manage_indexed_files dt_manage_workspace
        dt_define_custom_metadata
    ''',
    (False, True, False, True): '''
        dt_run_automation dt_run_script dt_import_template dt_run_chat_skill dt_apply_citation
        dt_refresh_record dt_maintain_database
    ''',
    (True, False, False, True): '''
        dt_chat_research
    ''',
    (True, False, True, False): '''
        dt_list_databases dt_search_records dt_list_records dt_lookup_records dt_get_selection
        dt_get_record_relations dt_list_automation dt_list_chat_models dt_read_sheet dt_verify_database
        dt_classify_record dt_compare_records dt_list_versions dt_read_records dt_get_visuals
        dt_inspect_script dt_list_reading_list dt_list_workspaces dt_get_pdf_outline dt_read_pdf_pages
    ''',
    (True, False, True, True): '''
        dt_transcribe_record dt_search_crossref dt_resolve_citation
    ''',
}
EXPECTED_HINTS = {name: hints for hints, names in _HINT_GROUPS.items() for name in names.split()}
TOOL_NAMES = set(EXPECTED_HINTS)
MCP_MODULES = set('''
    __init__.py __main__.py _imaging.py context.py http.py protocol.py schema.py
    stdio.py tools_core.py tools_doc_ai.py tools_power.py
'''.split())
NATIVE_NOISE = b'pydt4 test: raw FD 1 at Cocoa import\n'

# Enabled only for injected CLI runs, never for the untouched entry-point smoke tests.
# The import hook observes the real Cocoa import and writes raw bytes, not Python stdout.
CLI_PROBE = '''\
import importlib.abc
import os
import sys

if os.environ.get('PYDT4_TEST_WATCH_STDIO') == '1':
    class WatchCocoa(importlib.abc.MetaPathFinder):
        def find_spec(self, fullname, path=None, target=None):
            if fullname == 'pydt4.objc':
                if not os.path.samestat(os.fstat(1), os.fstat(2)) or sys.stdout is not sys.stderr:
                    os.write(2, b'Cocoa import preceded stdio protection\\n')
                    os._exit(1)  # Python can otherwise swallow exceptions from sitecustomize
                os.write(1, b'pydt4 test: raw FD 1 at Cocoa import\\n')

    sys.meta_path.insert(0, WatchCocoa())

try:
    import pydt4.mcp as cli
    original_main = cli.main
except Exception as exc:
    print(f'Could not install offline CLI fixture: {exc}', file=sys.stderr, flush=True)
    os._exit(1)

def app_factory():
    from test_mcp_wheel_e2e import OfflineApp
    return OfflineApp()

def main():
    return original_main(app_factory=app_factory)

cli.main = main
'''


def request(method, params=None, *, rid=1):
    frame = {'jsonrpc': '2.0', 'method': method}
    if rid is not None:
        frame['id'] = rid
    if params is not None:
        frame['params'] = params
    return frame


def modern(**params):
    return {'_meta': {VERSION: MODERN, CLIENT_CAPS: {}}, **params}


def run_checked(command, *, cwd, env, timeout=45):
    proc = subprocess.run(command, cwd=cwd, env=env, timeout=timeout, capture_output=True)
    if proc.returncode:
        raise AssertionError(f'{command!r} exited {proc.returncode}:\n'
                             f'{proc.stdout.decode(errors="replace")}\n{proc.stderr.decode(errors="replace")}')
    return proc.stdout.decode()


# Draft 2020-12 schema-bearing keywords. Literal values under keywords such as
# enum, default and examples are data and need no recursive schema check.
_SCHEMA_MAPS = ('properties', 'patternProperties', '$defs', 'definitions', 'dependentSchemas', 'dependencies')
_SCHEMA_SEQUENCES = ('allOf', 'prefixItems')
_SCHEMA_VALUES = ('items', 'additionalItems', 'contains', 'propertyNames', 'additionalProperties',
                  'unevaluatedProperties', 'unevaluatedItems', 'not', 'if', 'then', 'else', 'contentSchema')


def assert_schema(test, schema, path, *, output):
    test.assertIsInstance(schema, dict, path)
    test.assertFalse(schema.keys() & {'oneOf', 'anyOf'}, path)
    if not schema:
        open_fields = {'script_input', 'result', 'values', 'meta_data', 'details'}
        allowed_additional = path[-1] == 'additionalProperties' and (output or (len(path) >= 2 and path[-2] in open_fields))
        test.assertTrue(path[-1] in open_fields or allowed_additional, path)
    types = schema.get('type', ())
    if output and (types == 'object' or isinstance(types, list) and 'object' in types):
        test.assertIn('properties', schema, path)
    for keyword in _SCHEMA_MAPS:
        for key, child in schema.get(keyword, {}).items():
            if keyword != 'dependencies' or not isinstance(child, list):
                assert_schema(test, child, (*path, keyword, key), output=output)
    for keyword in _SCHEMA_SEQUENCES + _SCHEMA_VALUES:
        if keyword not in schema:
            continue
        child = schema[keyword]
        if keyword == 'additionalProperties' and child is False:
            continue
        if keyword in _SCHEMA_SEQUENCES or keyword == 'items' and isinstance(child, list):
            for index, item in enumerate(child):
                assert_schema(test, item, (*path, keyword, index), output=output)
        else:
            assert_schema(test, child, (*path, keyword), output=output)


def _schema_nodes(node):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _schema_nodes(value)
    elif isinstance(node, list):
        for value in node:
            yield from _schema_nodes(value)


def assert_tool_listing(test, tools):
    test.assertEqual(len(tools), 61)
    test.assertEqual({tool['name'] for tool in tools}, TOOL_NAMES)
    test.assertEqual({tool['name'] for tool in tools if 'outputSchema' in tool}, TOOL_NAMES)
    for tool in tools:
        name = tool['name']
        hints = tool['annotations']
        test.assertEqual(hints.keys(), {'title', *_HINT_NAMES}, name)
        test.assertIsInstance(hints['title'], str, name)
        test.assertTrue(hints['title'], name)
        for key, expected in zip(_HINT_NAMES, EXPECTED_HINTS[name]):
            test.assertIs(hints[key], expected, (name, key))
        for key in ('inputSchema', 'outputSchema'):
            schema = tool[key]
            test.assertEqual(schema['$schema'], 'https://json-schema.org/draft/2020-12/schema', (name, key))
            test.assertEqual(schema['type'], 'object', (name, key))
            test.assertIsInstance(schema['properties'], dict, (name, key))
            test.assertIsInstance(schema['required'], list, (name, key))
            test.assertIs(schema['additionalProperties'], False, (name, key))
            assert_schema(test, schema, (name, key), output=key == 'outputSchema')
            for node in _schema_nodes(schema):
                test.assertNotEqual(node.get('minItems'), 0, (name, key))
                if 'enum' in node:
                    test.assertNotIn('CreationDate', node['enum'], (name, key))


def tool_error(test, result):
    test.assertIs(result['isError'], True, result)
    test.assertNotIn('structuredContent', result)
    test.assertEqual([block['type'] for block in result['content']], ['text'])
    return json.loads(result['content'][0]['text'])['error']


@unittest.skipUnless(sys.platform == 'darwin', 'The packaged DEVONthink client requires macOS')
class WheelE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix='pydt4-wheel-e2e-')
        cls.addClassCleanup(temp.cleanup)
        cls.cwd = Path(temp.name).resolve()
        if cls.cwd.is_relative_to(ROOT):
            raise AssertionError('TMPDIR must be outside the source checkout')
        cls.env = {key: value for key, value in os.environ.items()
                   if key == 'UV_CACHE_DIR' or (
                       not key.startswith(('PYTHON', 'PYDT4_MCP_', 'PYDT4_TEST_', 'UV_'))
                       and key not in {'VIRTUAL_ENV', 'CONDA_PREFIX', 'MCP_BEARER_TOKEN'})}
        cls.env.update(PYTHONNOUSERSITE='1', TMPDIR=str(cls.cwd))
        uv = ['uv', '--offline', '--no-config', '--no-python-downloads']
        # setuptools writes build/ and egg-info beside pyproject.toml even with --out-dir.
        source = cls.cwd / 'source'
        shutil.copytree(ROOT / 'pydt4', source / 'pydt4', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        for name in ('README.md', 'LICENSE', 'MANIFEST.in', 'pyproject.toml'):
            shutil.copy2(ROOT / name, source)
        dist = cls.cwd / 'dist'
        run_checked([*uv, 'build', '--wheel', '--python', sys.executable, '--out-dir', str(dist), str(source)],
                    cwd=cls.cwd, env=cls.env, timeout=90)
        cls.wheel, = dist.glob('*.whl')
        shutil.rmtree(source)  # no source tree is available to the child processes

        cls.venv = cls.cwd / 'venv'
        run_checked([*uv, 'venv', '--python', sys.executable, str(cls.venv)], cwd=cls.cwd, env=cls.env)
        cls.python = str(cls.venv / 'bin/python')
        cls.console = str(cls.venv / 'bin/pydt4-mcp')
        run_checked([*uv, 'pip', 'install', '--no-deps', '--python', cls.python, str(cls.wheel)],
                    cwd=cls.cwd, env=cls.env)
        cls.probe = cls.venv / 'cli-probe'
        cls.probe.mkdir()
        cls.test_file = cls.probe / Path(__file__).name
        shutil.copy2(__file__, cls.test_file)
        from test_mcp_doc_ai import synthetic_pdf
        (cls.cwd / 'paper.pdf').write_bytes(synthetic_pdf(bookmarks=True))
        (cls.probe / 'sitecustomize.py').write_text(CLI_PROBE, encoding='utf-8')

    def test_wheel_contents_and_install_provenance(self):
        with ZipFile(self.wheel) as archive:
            entries = set(archive.namelist())
            required = {'pydt4/__init__.py', 'pydt4/config.py', 'pydt4/py.typed'}
            required |= {f'pydt4/mcp/{name}' for name in MCP_MODULES}
            self.assertEqual(required - entries, set())
            metadata, = (name for name in entries if name.endswith('.dist-info/METADATA'))
            self.assertIsNone(BytesParser().parsebytes(archive.read(metadata)).get_all('Requires-Dist'))
        self.assertTrue(Path(self.console).is_file() and os.access(self.console, os.X_OK))
        origin = run_checked([self.python, '-I', '-c', 'import pydt4; print(pydt4.__file__)'],
                             cwd=self.cwd, env=self.env)
        self.assertTrue(Path(origin.strip()).resolve().is_relative_to(self.venv), origin)

    def assert_server(self, server):
        self.assertEqual(server['name'], 'pydt4-mcp')
        self.assertTrue(server['version'])

    def assert_discovery(self, result):
        self.assertEqual(result['supportedVersions'], [MODERN, *LEGACY])
        self.assertEqual(result['resultType'], 'complete')
        self.assert_server(result['_meta'][SERVER_INFO])

    def assert_listing(self, result):
        assert_tool_listing(self, result['tools'])

    def assert_call(self, reply, injected, *, stateless):
        if not injected:
            self.assertEqual(reply['error']['code'], -32602)  # unknown tool; does not contact DEVONthink
            return
        result = reply['result']
        self.assertIs(result['isError'], False, result)
        expected = {
            'databases': [{'uuid': 'fixture-db', 'name': 'Fixture'}], 'privacy_mode': 'enforced_dt4',
            'label_names': ['Fixture Label'],
        }
        self.assertEqual(result['structuredContent'], expected)
        self.assertEqual(json.loads(result['content'][0]['text']), expected)
        if stateless:
            self.assertEqual(result['resultType'], 'complete')
            self.assert_server(result['_meta'][SERVER_INFO])
        else:
            self.assertNotIn('resultType', result)

    def cli_env(self, injected, *, stdio=False):
        if not injected:
            return self.env.copy()
        return dict(self.env, PYTHONPATH=str(self.probe), PYDT4_TEST_WATCH_STDIO='1' if stdio else '0')

    def test_installed_stdio_entry_points(self):
        for command in ([self.console], [self.python, '-m', 'pydt4.mcp']):
            for injected in (False, True):
                with self.subTest(command=command, app_factory=injected):
                    name = 'dt_list_databases' if injected else 'not_a_tool'
                    requests = [
                        request('server/discover', {'_meta': {VERSION: MODERN}}, rid=1),
                        request('tools/list', modern(), rid=2),
                        request('tools/call', modern(name=name), rid=3),
                        request('tools/list', {'_meta': {VERSION: MODERN}}, rid=4),
                        request('tools/list', {'_meta': {VERSION: 'future'}}, rid=5),
                    ]
                    for offset, version in enumerate(LEGACY, start=1):
                        rid = offset * 10
                        requests.extend([
                            request('initialize', {'protocolVersion': version}, rid=rid),
                            request('notifications/initialized', rid=None),
                            request('ping', rid=rid + 1),
                            request('tools/list', rid=rid + 2),
                            request('tools/call', {'name': name}, rid=rid + 3),
                        ])
                    frames = b''.join(json.dumps(frame).encode() + b'\n' for frame in requests)
                    args = ['--terminology', 'dt4'] if injected else []
                    proc = subprocess.run([*command, *args], input=frames, capture_output=True, cwd=self.cwd,
                                          env=self.cli_env(injected, stdio=True), timeout=20)
                    self.assertEqual(proc.returncode, 0, proc.stderr.decode(errors='replace'))
                    if injected:
                        self.assertIn(NATIVE_NOISE, proc.stderr)
                    # Parse every line: raw Cocoa/ObjC output or notification replies must not be on stdout.
                    replies = [json.loads(line) for line in proc.stdout.splitlines()]
                    self.assertEqual([r['id'] for r in replies], [r['id'] for r in requests if 'id' in r])
                    self.assertTrue(all(r['jsonrpc'] == '2.0' for r in replies))
                    by_id = {r['id']: r for r in replies}
                    self.assert_discovery(by_id[1]['result'])
                    self.assert_listing(by_id[2]['result'])
                    self.assertEqual(by_id[2]['result']['resultType'], 'complete')
                    self.assert_call(by_id[3], injected, stateless=True)
                    self.assertEqual(by_id[4]['error']['code'], -32602)
                    self.assertEqual(by_id[5]['error']['code'], -32022)
                    for offset, version in enumerate(LEGACY, start=1):
                        rid = offset * 10
                        init = by_id[rid]['result']
                        self.assertEqual(init['protocolVersion'], version)
                        self.assert_server(init['serverInfo'])
                        self.assertEqual(by_id[rid + 1]['result'], {})
                        self.assert_listing(by_id[rid + 2]['result'])
                        self.assert_call(by_id[rid + 3], injected, stateless=False)

    @staticmethod
    def profile_probe():
        # Both profiles reject this request before resolving the UUID or sending an Apple Event.
        return request('tools/call', {'name': 'dt_update_content', 'arguments': {
            'uuids': ['unused'], 'text': 'unwritten', 'mode': 'invalid-mode',
        }})

    def test_installed_stdio_terminology_selection(self):
        key = 'PYDT4_MCP_TERMINOLOGY'
        auto = 'dt4' if Path('/Applications/DEVONthink.app').exists() else 'dt3'
        frame = json.dumps(self.profile_probe()).encode() + b'\n'
        for flag, value, profile in (('dt3', 'dt4', 'dt3'), ('dt4', 'dt3', 'dt4'), ('auto', 'dt3', auto),
                                     (None, 'dt3', 'dt3'), (None, 'dt4', 'dt4'), (None, 'auto', auto),
                                     ('invalid', 'dt4', None), (None, 'invalid', None)):
            with self.subTest(flag=flag, env=value):
                cmd = [self.console, *(['--terminology', flag] if flag else [])]
                proc = subprocess.run(cmd, input=frame, capture_output=True, cwd=self.cwd,
                                      env=self.env | {key: value}, timeout=10)
                if profile is None:
                    self.assertEqual(proc.returncode, 2, proc.stderr.decode())
                    self.assertIn(('terminology' if flag else key).encode(), proc.stderr)
                    self.assertEqual(proc.stdout, b'')
                else:
                    self.assertEqual(proc.returncode, 0, proc.stderr.decode())
                    result = json.loads(proc.stdout)['result']
                    self.assertEqual(tool_error(self, result)['code'],
                                     'unsupported_dt3' if profile == 'dt3' else 'validation_error')

    @contextmanager
    def http_server(self, injected, *args, **extra_env):
        env = self.cli_env(injected) | extra_env | {'MCP_BEARER_TOKEN': 'wheel-test-token'}
        proc = subprocess.Popen([self.console, '--http', '127.0.0.1:0', *args], cwd=self.cwd, env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            self.assertTrue(select.select([proc.stderr], [], [], 10)[0], 'HTTP readiness timed out')
            line = proc.stderr.readline()
            match = re.fullmatch(rb'pydt4-mcp listening on http://127\.0\.0\.1:([1-9]\d*)/mcp\n', line)
            self.assertIsNotNone(match, line)
            yield int(match[1])
        finally:
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate(timeout=5)

    def test_installed_http_protocols(self):
        for injected in (False, True):
            with self.subTest(app_factory=injected), self.http_server(injected) as port:
                self.check_http(port, injected)

    def test_installed_http_terminology_selection(self):
        frame = json.dumps(self.profile_probe())
        with self.http_server(False, '--terminology', 'dt3', PYDT4_MCP_TERMINOLOGY='dt4') as port:
            with closing(http.client.HTTPConnection('127.0.0.1', port, timeout=5)) as conn:
                conn.request('POST', '/mcp', frame, headers={'Authorization': 'Bearer wheel-test-token'})
                response = conn.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(tool_error(self, json.load(response)['result'])['code'], 'unsupported_dt3')

    def check_http(self, port, injected):
        auth = {'Authorization': 'Bearer wheel-test-token'}

        def exchange(frame=None, *, verb='POST', headers=None):
            body = None if frame is None else json.dumps(frame)
            with closing(http.client.HTTPConnection('127.0.0.1', port, timeout=5)) as conn:
                conn.request(verb, '/mcp', body, headers=auth if headers is None else headers)
                res = conn.getresponse()
                raw = res.read()
                reply = json.loads(raw) if raw else None
                if reply is not None:
                    self.assertEqual(res.headers['Content-Type'], 'application/json')
                    self.assertEqual((reply['jsonrpc'], reply['id']), ('2.0', frame['id']))
                return res.status, res.headers, reply

        def post(method, params=None, *, version=MODERN, extra=None, rid=1):
            headers = auth | {'MCP-Protocol-Version': version}
            if version == MODERN:
                headers['Mcp-Method'] = method
            code, _, reply = exchange(request(method, params, rid=rid), headers=headers | (extra or {}))
            return code, reply

        def result(code_reply):
            code, reply = code_reply
            self.assertEqual(code, 200, reply)
            return reply['result']

        def error(code_reply, status, rpc_code):
            code, reply = code_reply
            self.assertEqual((code, reply['error']['code']), (status, rpc_code))

        status, headers, body = exchange(request('ping'), headers={'Authorization': 'Bearer wrong'})
        self.assertEqual((status, headers['WWW-Authenticate'], body), (401, 'Bearer', None))
        self.assertEqual(exchange(request('ping'), headers=auth | {'Origin': 'https://bad.example'})[::2], (403, None))
        status, headers, body = exchange(verb='GET')
        self.assertEqual((status, headers['Allow'], body), (405, 'POST', None))

        self.assert_discovery(result(post('server/discover', {'_meta': {VERSION: MODERN}},
                                          extra={'Origin': 'http://localhost:8765'})))
        self.assert_listing(result(post('tools/list', modern())))
        self.assertEqual(post('notifications/initialized', modern(), rid=None), (202, None))
        error(post('tools/list', modern(), extra={'Mcp-Method': 'tools/call'}), 400, -32020)
        error(post('tools/list', {'_meta': {VERSION: MODERN}}), 400, -32602)
        error(post('tools/list', version='future'), 400, -32022)
        error(post('no_such_method', modern()), 404, -32601)

        name = 'dt_list_databases' if injected else 'not_a_tool'
        params = modern(name=name)
        error(post('tools/call', params), 400, -32020)
        error(post('tools/call', params, extra={'Mcp-Name': 'dt_read_records'}), 400, -32020)
        error(post('tools/call', params, extra={'Mcp-Name': '=?base64?*?='}), 400, -32020)
        encoded = base64.b64encode(name.encode()).decode()
        for name_header in (name, f'=?base64?{encoded}?='):
            status, reply = post('tools/call', params, extra={'Mcp-Name': name_header})
            self.assertEqual(status, 200 if injected else 400, reply)
            self.assert_call(reply, injected, stateless=True)

        for version in LEGACY:
            init = result(post('initialize', {'protocolVersion': version}, version=version))
            self.assertEqual(init['protocolVersion'], version)
            self.assert_server(init['serverInfo'])
            self.assertEqual(post('notifications/initialized', version=version, rid=None), (202, None))
            self.assertEqual(result(post('ping', version=version)), {})
            self.assert_listing(result(post('tools/list', version=version)))
            status, reply = post('tools/call', {'name': name}, version=version)
            self.assertEqual(status, 200 if injected else 400, reply)
            self.assert_call(reply, injected, stateless=False)

    def test_handler_and_terminology_suite_from_installed_wheel(self):
        env = dict(self.env, PYDT4_TEST_WHEEL_PROVENANCE=str(self.venv))
        run_checked([self.python, '-I', str(self.test_file), '-v'], cwd=self.cwd, env=env)


# Primary owners and exclusions are keyed by exact DT4 scripting dictionary names.
_DISPOSITION_GROUPS = {
    'dt_search_records': 'searchCmd',
    'dt_lookup_records': (
        'lookupCommentCmd lookupFileCmd lookupPathCmd lookupUrlCmd lookupRecordsWithContentHashCmd'
    ),
    'dt_read_records': 'getRecordWithUUIDCmd',
    'dt_create_record': 'createCmd',
    'dt_create_group_path': 'createLocationCmd existsLocationCmd getRecordAtLocationCmd',
    'dt_import_file': 'importCmd indexCmd',
    'dt_import_attachments': 'importAttachmentsCmd',
    'dt_capture_url': 'createFormattedNoteCmd createMarkdownCmd createPDFDocumentCmd createWebDocumentCmd',
    'dt_set_custom_metadata': 'addMetadataCmd',
    'dt_set_reminder': 'addReminderCmd',
    'dt_set_tags': 'addTagsCmd removeTagsCmd',
    'dt_move_records': 'moveCmd',
    'dt_update_content': 'updateCmd',
    'dt_set_front_matter': 'updateFrontMatterCmd',
    'dt_define_custom_metadata': 'defineCustomMetadataCmd',
    'dt_copy_records': 'duplicateCmd replicateCmd',
    'dt_merge_records': 'mergeCmd',
    'dt_export_records': 'exportCmd',
    'dt_list_automation': 'imprinterConfigurationNamesCmd',
    'dt_run_automation': 'performBatchConfigurationCmd performRuleCmd',
    'dt_import_template': 'importTemplateCmd',
    'dt_chat_research': 'performChatResearchCmd',
    'dt_list_chat_models': 'getChatCapabilitiesForEngineCmd getChatModelsForEngineCmd',
    'dt_read_sheet': 'getCellCmd',
    'dt_edit_sheet': 'addRowCmd deleteRowCmd setCellCmd',
    'dt_verify_database': 'verifyDataIntegrityCmd verifyDatabaseCmd',
    'dt_classify_record': 'classifyCmd',
    'dt_compare_records': 'similarCmd',
    'dt_list_versions': 'getVersionsCmd',
    'dt_manage_version': 'restoreRecordWithCmd saveVersionCmd',
    'dt_transcribe_record': 'transcribeCmd',
    'dt_mark_record': 'markCmd',
    'dt_summarize_highlights': 'summarizeHighlightsCmd summarizeMentionsCmd',
    'dt_ai_summarize': 'summarizeContentsCmd',
    'dt_run_chat_skill': 'performChatSkillCmd',
    'dt_ocr': 'convertImageCmd ocrCmd',
    'dt_convert_record': 'convertCmd',
    'dt_imprint_pdf': 'imprintCmd imprintConfigurationCmd',
    'dt_search_crossref': 'searchCrossRefCmd',
    'dt_resolve_citation': 'resolveBookMetadataCmd resolveDOIMetadataCmd',
    'dt_download_pdf_from_doi': 'downloadPDFFromDOICmd',
    'dt_add_to_reading_list': 'addItemToReadingListCmd',
    'dt_refresh_record': 'refreshRecordCmd',
    'dt_maintain_database': 'compressDatabaseCmd optimizeDatabaseCmd synchronizeCmd',
    'dt_manage_indexed_files': 'consolidateCmd deconsolidateCmd',
    'dt_open_in_ui': 'loadWorkspaceCmd openTabCmd openWindowCmd showSearchCmd',
    'dt_manage_workspace': 'deleteWorkspaceCmd saveWorkspaceCmd',
    'excluded:sdk-only-concordance': 'getKeywordsCmd getWordsCmd',
    'excluded:sdk-only-feed-markup': 'convertFeedCmd getFeedItemsCmd getFeedsCmd',
    'excluded:upstream-dt4-defect-export-website': 'exportWebsiteCmd',
    'excluded:sdk-only-thumbnail-maintenance': 'createThumbnailCmd deleteThumbnailCmd updateThumbnailCmd',
    'excluded:rich-text-formatting': (
        'boldCmd italicizeCmd plainCmd reformatCmd strikeCmd unboldCmd underlineCmd unitalicizeCmd '
        'unstrikeCmd ununderlineCmd'
    ),
    'excluded:UI-only': (
        'displayDateEditorCmd enterNameCmd enterUserPasswordCmd hideProgressCmd pasteCmd printCmd '
        'scrollToVisibleCmd selectGroupCmd showProgressCmd stepProgressCmd'
    ),
    'excluded:generative-chat': (
        'displayChatDialogCmd downloadImageForPromptCmd getChatResponseForMessageCmd summarizeTextCmd'
    ),
    'excluded:app-or-database-lifecycle': 'closeCmd createDatabaseCmd openDatabaseCmd quitCmd saveCmd',
    'excluded:unscoped-destructive-write': 'deleteCmd',
    'excluded:raw-object-model': 'countCmd existsCmd makeCmd',
    'excluded:alternate-lookup-or-metadata': (
        'addFrontMatterCmd existsCommentCmd existsFileCmd existsPathCmd '
        'existsRecordWithContentHashCmd existsUrlCmd findTagsCmd getDatabaseWithIDCmd '
        'getDatabaseWithUUIDCmd getFrontMatterCmd getMetadataCmd getMetadataOfCmd '
        'getRecordWithIDCmd'
    ),
    'excluded:generic-network-or-download-queue': (
        'addDownloadCmd downloadCmd downloadHtmlCmd downloadJsonCmd startDownloadsCmd stopDownloadsCmd'
    ),
    'excluded:generic-web-content-utilities': (
        'getDataCmd getFaviconCmd getFramesCmd getImagesCmd getLinksCmd getObjectsCmd getRichTextCmd '
        'getSheetsAndScriptsCmd getTextCmd getTitleCmd'
    ),
    'excluded:arbitrary-JavaScript': 'doJavaScriptCmd',
    'excluded:generic-export-or-attachment-transfer': 'exportTagsCmd',
    'excluded:app-log': 'logCmd',
}
DISPOSITION = {command: owner for owner, commands in _DISPOSITION_GROUPS.items() for command in commands.split()}


class OfflineCollection(list):
    def __getitem__(self, index):
        if index == 'uuid':
            return [record.uuid for record in self]
        return super().__getitem__(index)

    def whose(self, predicate):
        from pydt4.aevent import EnumValue, unpack

        desc = predicate.desc
        assert unpack(desc.param('relo')) == EnumValue('=   ')
        field = {'pnam': 'name', 'DTxi': 'exclude_from_chat'}[unpack(desc.param('obj1').param('seld')).code]
        value = unpack(desc.param('obj2'))
        return OfflineCollection(record for record in self if getattr(record, field) == value)


class OfflineApp:
    """In-memory SDK stand-in, shared by the CLI injection and installed dispatcher cases."""

    def __init__(self, version='dt4'):
        from pydt4 import TerminologyProfile

        self.terminology = TerminologyProfile(version)
        self.records = {}
        self.log = []
        self.on_rule = lambda record, event: True
        self.current_database = self.db = SimpleNamespace(uuid='fixture-db', name='Fixture',
                                                           exclude_from_chat=False, versioning=True, invalid_records=2,
                                                           contents=OfflineCollection(), parents=OfflineCollection(),
                                                           tag_groups=OfflineCollection(), smart_groups=OfflineCollection())
        self.databases = [self.db]
        self.label_names = ['Fixture Label']
        self.reading_list = [{'pURL': 'x-devonthink-item://doc', 'DNti': 'Draft'}]
        self.db.root = self.record('root', 'Root', kind='group')
        self.db.incoming_group = self.incoming_group = self.record('inbox', 'Inbox', parent=self.db.root, kind='group')
        self.db.trash_group = self.record('trash', 'Trash', parent=self.db.root, kind='group')
        self.doc = self.record('doc', 'Draft', parent=self.incoming_group)
        self.sheet = self.record('sheet', 'Budget', parent=self.incoming_group, kind='sheet',
                                 columns=['Amount'], cells=[['old']])
        self.doc.outgoing_references = [self.sheet]
        self.doc.unlinked_wiki_links = ['Mention']
        self.current_group = self.incoming_group
        self.current_chat_engine = self.terminology.resolve_enum('ChatEngine', 'Ollama') if version == 'dt4' else None
        self.current_chat_model = 'offline-model'
        self.paths = {}
        self.workspaces = ['Research']
        self.sequence = 0

    def record(self, uuid, name, *, parent=None, kind='markdown', **props):
        rec = SimpleNamespace(uuid=uuid, name=name, database=self.db, parents=[parent] if parent else [],
                              location=f'/{parent.name}/' if parent else '/', record_type=kind, exclude_from_chat=False,
                              number_of_replicants=0, tags=[], unread=False, state=False, label=0, rating=0,
                              comment='', creation_date=None, plain_text='fixture text', children=[], indexed=False)
        vars(rec).update(props)
        self.records[uuid] = rec
        (self.db.parents if kind == 'group' else self.db.contents).append(rec)
        if parent is not None:
            parent.children.append(rec)
        return rec

    def get_record_with_uuid(self, uuid, in_=None):
        rec = self.records.get(uuid)
        return rec if in_ is None or in_ is self.db else None

    def dispatch_rule_event(self, record, trigger):
        code = self.terminology.resolve_enum('RuleEvent', trigger).code
        self.log.append(('rule', record.uuid, code))
        return self.on_rule(record, code)

    def search(self, query, in_=None, comparison=None, exclude_subgroups=False):
        return [rec for rec in self.records.values() if query in rec.name]

    def create_record_with(self, properties, in_=None):
        self.sequence += 1
        rec = self.record(f'new-{self.sequence}', properties.get('name', 'Untitled'), parent=in_,
                          kind=self.terminology.enum_name('DataType', properties['type'].code),
                          plain_text=properties.get('plain_text', ''))
        self.log.append(('create', rec.uuid))
        return rec

    def create_markdown(self, url, *, in_=None, name=None, readability=None):
        from pydt4.aevent import EnumValue

        return self.create_record_with({'name': name or url, 'type': EnumValue('mkdn')}, in_=in_)

    def summarize_highlights(self, *, records, to, in_=None):
        rec = self.create_record_with({'name': 'Highlights', 'type': to}, in_=in_)
        self.log.append(('native-rule', rec.uuid, 'rv01'))
        self.on_rule(rec, 'rv01')
        rec.plain_text = records[0].plain_text
        return rec

    def move(self, record, to, *, from_=None):
        self.log.append(('move', record.uuid, to.uuid))
        return self.place(record, to)

    @staticmethod
    def place(record, group):
        for parent in record.parents:
            parent.children.remove(record)
        group.children.append(record)
        record.parents = [group]
        record.location = f'/{group.name}/'
        return record

    def set_cell(self, *, column, row, to, target=None):
        target.cells[row - 1][column - 1] = to
        return True

    def smart_rules(self, *, include_disabled=False, include_details=False):
        return [dict(name='File Draft', path=['File Draft'], enabled=True, effective_enabled=True, risk_known=True,
                     trigger_mask=1, database_ids=[], action_opcodes=[], decode_status='ok',
                     flags=dict(interactive=False, script=False, external_or_ai=False, destructive=False))]

    def perform_rule(self, *, name=None, record=None, trigger=None):
        self.log.append(('named-rule', record.uuid, name))
        record.tags.append('filed')
        return True

    def verify_database(self, database):
        return database.invalid_records

    def compare(self, record=None, content=None, to=None, comparison=None):
        return [self.sheet] if record is self.doc else []

    def convert(self, record, *, in_=None, to=None):
        return self.create_record_with({'name': record.name, 'type': to, 'plain_text': record.plain_text}, in_=in_)

    def get_versions(self, *, record):
        return [self.records['prior-version']] if record is self.doc else []

    def search_crossref(self, query, *, maximum_results=None, contact_email=None):
        citations = [{'title': 'Offline paper', 'doi': '10.1234/fixture'}] if query == 'Offline paper' else []
        return citations[:maximum_results]


    def lookup_records_with_content_hash(self, content_hash, *, in_=None):
        return [self.doc] if content_hash == 'fixture-hash' else []

    def exists_location(self, location, in_=None):
        return location in self.paths

    def get_record_at(self, location, in_=None):
        return self.paths[location]

    def create_location(self, location, in_=None):
        kind = self.terminology.resolve_enum('DataType', 'group')
        group = self.create_record_with(dict(name=location.strip('/'), type=kind), in_=in_.root)
        self.paths[location] = group
        return group

    def import_path(self, path, *, to=None, name=None, type=None):
        kind = type or self.terminology.resolve_enum('DataType', 'markdown')
        return self.create_record_with(dict(name=name or Path(path).stem, type=kind), in_=to)

    def import_attachments(self, *, record, to=None):
        return [self.import_path('Attachment.md', to=to)]

    def duplicate(self, record, to):
        kind = self.terminology.resolve_enum('DataType', record.record_type)
        return self.create_record_with(dict(name=record.name, type=kind), in_=to)

    def merge(self, records, in_=None):
        kind = self.terminology.resolve_enum('DataType', 'markdown')
        text = ' '.join(record.plain_text for record in records)
        return self.create_record_with(dict(name='Merged', type=kind, plain_text=text), in_=in_)

    def export(self, record, to):
        path = Path(to) / 'exported.md'
        path.write_text(record.plain_text, encoding='utf-8')
        return str(path)

    def inspect_automation_script(self, relative_path, *, kind='script', scope='user_scripts'):
        return dict(source='return theInput', handlers=['scriptOutput'], interactive_ui=False)

    def run_automation_script(self, relative_path, *, scope='user_scripts', entrypoint='auto',
                              record_uuids=(), script_input=None):
        assert entrypoint == 'script_output' and record_uuids == ['doc']
        return script_input

    def resolve_automation_path(self, kind, relative_path, *, scope=None):
        return Path(relative_path)

    def instantiate_template(self, relative_path, *, to):
        return dict(kind='static_template', record=self.import_path(relative_path, to=to), script_result=None)

    def perform_chat_research(self, query, *, sources, maximum_results):
        assert sources == ['PubMed']
        return [dict(DNti='Research hit', pURL='https://example.invalid', CHat='Author', DNtc='Offline result')]

    def get_chat_models_for_engine(self, engine):
        return [self.current_chat_model]

    def get_chat_capabilities_for_engine(self, engine, *, model):
        assert model == self.current_chat_model
        return dict(CHcw=8192, CHvi=True, CHds=False)

    def get_cell(self, *, column, row, target=None):
        return target.cells[row - 1][column - 1]

    def classify(self, record, *, in_=None, comparison=None):
        return [self.incoming_group]

    def transcribe(self, *, record, language=None, timestamps=None):
        return '離線轉錄'

    def mark(self, *, record, terms, as_=None, case_insensitive=None, anchored=None,
             first_occurrence=None, to=None, destination_page=None, color=None, comment=None):
        return len(terms)

    def define_custom_metadata(self, identifier, *, as_=None, title=None, values=None, format=None, currency=None):
        return {'MDid': identifier, 'DNti': title or identifier.capitalize(), 'MDty': as_,
                'MDfm': format, 'MDcu': currency, 'MDvl': values}

    def add_metadata(self, value, *, for_, to):
        to.custom_meta_data = {**getattr(to, 'custom_meta_data', {}), for_: value}
        return True

    def add_reminder(self, properties, *, to):
        to.reminder = properties
        return properties

    def update(self, *, record, text, mode, url=None):
        record.plain_text = text
        return True

    def update_front_matter(self, *, record, values):
        record.front_matter = {**(getattr(record, 'front_matter', None) or {}),
                               **{k: v for k, v in values.items() if v not in (None, '')}}
        return True

    def summarize_contents(self, *, records, to, in_=None, as_=None):
        return self.create_record_with(dict(name='AI Summary', type=self.terminology.resolve_enum('SummaryType', to),
                                            plain_text='Offline summary'), in_=in_)

    def perform_chat_skill(self, *, name, message=None, record=None, model=None, engine=None):
        return f'{name}: {record[0].uuid}'

    def ocr(self, *, file, attributes=None, rotation=None, to=None, type=None, waiting_for_reply=True):
        kind = self.terminology.resolve_enum('DataType', 'pdf')
        return self.create_record_with(dict(name='OCR output', type=kind), in_=to)

    def imprint_configuration(self, configuration, *, record, waiting_for_reply=None):
        return configuration == 'Approved'

    def save_version(self, *, record):
        return self.duplicate(record, self.incoming_group)

    def resolve_doi_metadata(self, doi=None, *, record=None, apply=None, rename=None, contact_email=None):
        assert type(apply) is bool and type(rename) is bool
        if apply:
            record.meta_data = {'Ddoi': doi}
            if rename:
                record.name = 'Offline paper'
        return {'Ddoi': doi, 'DNti': 'Offline paper'}

    def download_pdf_from_doi(self, doi, *, to, name=None, contact_email=None):
        kind = self.terminology.resolve_enum('DataType', 'pdf')
        return self.create_record_with(dict(name=name or 'Downloaded PDF', type=kind), in_=to)

    def add_item_to_reading_list(self, *, record=None, title=None, url=None):
        self.reading_list.append({'pURL': url or f'x-devonthink-item://{record.uuid}', 'DNti': title})
        return True

    def refresh_record(self, *, record):
        record.plain_text = 'refreshed'
        return True

    def optimize_database(self, database):
        return database is self.db

    def consolidate(self, record):
        record.indexed = False
        return True

    def open_tab(self, *, record):
        return SimpleNamespace(record=record)

    def save_workspace(self, name):
        self.workspaces.append(name)
        return True


class InstalledWheelBehavior(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from pydt4 import __file__ as package_file

        # This suite is selected only in a subprocess, without a checkout on sys.path.
        expected = Path(os.environ['PYDT4_TEST_WHEEL_PROVENANCE'])
        if Path(sys.prefix) != expected or not Path(package_file).resolve().is_relative_to(expected):
            raise AssertionError(f'Expected an installed wheel inside the isolated venv, got {package_file}')

    def setUp(self):
        from pydt4.mcp.protocol import create_dispatcher

        self.app = OfflineApp()
        self.dispatcher = create_dispatcher(app_factory=lambda: self.app, auto_smart_rules=True, include_excluded=False)
        status, reply = self.dispatcher.dispatch(request('tools/list', modern()))
        self.assertEqual(status, 200)
        self.schemas = {item['name']: item for item in reply['result']['tools']}

    def call(self, tool, **args):
        from pydt4.mcp.schema import SchemaValidator

        status, reply = self.dispatcher.dispatch(request('tools/call', modern(name=tool, arguments=args)))
        self.assertEqual(status, 200, reply)
        result = reply['result']
        self.assertIs(result['isError'], False, result)
        self.assertEqual(result['resultType'], 'complete')
        self.assertEqual(result['content'][0]['type'], 'text')
        SchemaValidator.validate(result['structuredContent'], self.schemas[tool]['outputSchema'])
        self.assertEqual(json.loads(result['content'][0]['text']), result['structuredContent'])
        return result

    def data(self, tool, **args):
        return self.call(tool, **args)['structuredContent']

    def test_all_tools_through_installed_dispatcher(self):
        from pydt4.mcp.protocol import encode_reply

        def state():
            return pickle.dumps((self.app.records, self.app.reading_list, self.app.workspaces, self.app.log))

        self.app.doc.plain_text = '離線筆記'
        self.app.record('paper', 'Paper', kind='PDF document', parent=self.app.incoming_group,
                        path=str(Path.cwd() / 'paper.pdf'))
        self.app.doc.thumbnail = base64.b64decode('R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7')
        self.app.record('prior-version', 'Prior draft', parent=self.app.incoming_group)
        self.app.record('spare', 'Spare', parent=self.app.incoming_group)
        self.app.doc.indexed = True
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'local.md'
            source.write_text('local fixture', encoding='utf-8')
            cases = {
                'dt_list_databases': ({}, ('label_names',), ['Fixture Label']),
                'dt_search_records': (dict(query='Draft', fields=['name']), ('items',), [{'uuid': 'doc', 'name': 'Draft'}]),
                'dt_list_records': (dict(where={'name': 'Draft'}, fields=['name']), ('items', 0, 'uuid'), 'doc'),
                'dt_lookup_records': (dict(by='content_hash', value='fixture-hash', fields=['name']), ('items', 0, 'uuid'), 'doc'),
                'dt_get_selection': (dict(scope='current_group', fields=['name']), ('items', 0, 'uuid'), 'inbox'),
                'dt_get_record_relations': (dict(uuid='doc', kinds=['outgoing_references'], fields=['name']),
                                            ('outgoing_references', 0, 'uuid'), 'sheet'),
                'dt_create_record': (dict(items=[dict(type='markdown', name='Created')]), ('succeeded', 0, 'index'), 0),
                'dt_create_group_path': (dict(location='/Projects'), ('created',), True),
                'dt_import_file': (dict(path=str(source)), ('record_view', 'record', 'name'), 'local'),
                'dt_import_attachments': (dict(uuid='doc'), ('succeeded', 0, 'uuid'), 'new-4'),
                'dt_capture_url': (dict(url='https://example.invalid/clip'), ('format',), 'markdown'),
                'dt_update_records': (dict(uuids=['doc'], changes={'name': 'Revised'}), ('succeeded', 0, 'uuid'), 'doc'),
                'dt_set_tags': (dict(uuids=['spare'], tags=['checked'], mode='add'), ('succeeded', 0, 'uuid'), 'spare'),
                'dt_update_content': (dict(uuids=['spare'], text='updated', mode='replacing'), ('succeeded', 0, 'uuid'), 'spare'),
                'dt_set_custom_metadata': (dict(uuids=['spare'], values={'stage': 'done'}), ('succeeded', 0, 'uuid'), 'spare'),
                'dt_set_front_matter': (dict(uuids=['spare'], values={'status': 'ok'}), ('succeeded', 0, 'uuid'), 'spare'),
                'dt_set_reminder': (dict(uuids=['spare'], reminder=dict(schedule='once', due_date='2026-11-01T12:00:00Z')),
                                    ('succeeded', 0, 'uuid'), 'spare'),
                'dt_move_records': (dict(uuids=['spare'], destination_group_uuid='new-2'),
                                    ('succeeded', 0, 'destination_uuid'), 'spare'),
                'dt_copy_records': (dict(mode='duplicate', uuids=['doc'], destination_group_uuid='inbox'),
                                    ('succeeded', 0, 'destination_uuid'), 'new-6'),
                'dt_merge_records': (dict(uuids=['doc', 'sheet']), ('succeeded', 0, 'uuid'), 'new-7'),
                'dt_get_pdf_outline': (dict(uuid='paper'), ('items', 0, 'title'), 'Introduction'),
                'dt_read_pdf_pages': (dict(uuid='paper', pages=[1]), ('items', 0, 'page'), 1),
                'dt_trash_records': (dict(uuids=['spare']), ('outcomes', 0, 'write'), 'committed'),
                'dt_export_records': (dict(uuids=['doc'], destination_dir=folder), ('succeeded', 0, 'exported_path'),
                                      str(Path(folder) / 'exported.md')),
                'dt_list_automation': (dict(kinds=['rules']), ('rules', 0, 'name'), 'File Draft'),
                'dt_run_automation': (dict(kind='rule', target='File Draft', uuids=['doc']), ('succeeded', 0, 'result'), True),
                'dt_run_script': (dict(relative_path='Echo.applescript', entrypoint='script_output', uuids=['doc'],
                                       script_input={'text': 'fixture'}), ('result',), {'text': 'fixture'}),
                'dt_import_template': (dict(template_path='Note.md', destination_group_uuid='inbox'),
                                       ('record_view', 'record', 'name'), 'Note'),
                'dt_chat_research': (dict(query='fixture', sources=['pubmed'], max_chars_per_hit=7), ('hits', 0, 'text'), 'Offline'),
                'dt_list_chat_models': (dict(include_capabilities=True), ('engines', 0, 'capabilities', 0, 'context_window'), 8192),
                'dt_read_sheet': (dict(uuid='sheet', row=1, column_index=1), ('cell',), 'old'),
                'dt_verify_database': (dict(database='Fixture'), ('invalid_count',), 2),
                'dt_classify_record': (dict(uuid='doc'), ('records', 0, 'uuid'), 'inbox'),
                'dt_compare_records': (dict(uuid='doc'), ('records', 0, 'uuid'), 'sheet'),
                'dt_list_versions': (dict(uuid='doc'), ('versions', 0, 'uuid'), 'prior-version'),
                'dt_read_records': (dict(uuids=['doc'], fields=['plain_text']), ('items',),
                                    [{'uuid': 'doc', 'plain_text': '離線筆記'}]),
                'dt_define_custom_metadata': (dict(identifier='stage', value_type='set', values=['Draft']),
                                              ('definition', 'identifier'), 'stage'),
                'dt_get_visuals': (dict(kind='thumbnail', uuid='doc'), ('items', 0, 'mime_type'), 'image/gif'),
                'dt_transcribe_record': (dict(uuid='doc'), ('text',), '離線轉錄'),
                'dt_inspect_script': (dict(relative_path='Echo.applescript'), ('handlers',), ['scriptOutput']),
                'dt_edit_sheet': (dict(op='set_cell', uuid='sheet', row=1, column_index=1, to='new cell'), ('ok',), True),
                'dt_mark_record': (dict(uuid='doc', terms=['text']), ('marked_count',), 1),
                'dt_summarize_highlights': (dict(kind='highlights', uuids=['doc']), ('plain_text',), '離線筆記'),
                'dt_ai_summarize': (dict(uuids=['doc']), ('plain_text',), 'Offline summary'),
                'dt_run_chat_skill': (dict(name='Fixture', uuids=['doc']), ('text',), 'Fixture: doc'),
                'dt_ocr': (dict(file_path=str(source)), ('record_view', 'record', 'name'), 'OCR output'),
                'dt_convert_record': (dict(uuid='doc', convert_type='HTML'), ('record_view', 'record', 'record_type'), 'HTML'),
                'dt_imprint_pdf': (dict(uuid='doc', configuration='Approved'), ('imprinted',), True),
                'dt_manage_version': (dict(op='save', uuid='doc'), ('saved',), True),
                'dt_search_crossref': (dict(query='Offline paper', maximum_results=1), ('matches', 0, 'doi'), '10.1234/fixture'),
                'dt_resolve_citation': (dict(by='doi', doi='10.1234/fixture', uuid='doc'), ('metadata', 'Ddoi'), '10.1234/fixture'),
                'dt_apply_citation': (dict(by='doi', doi='10.1234/fixture', uuid='doc', rename_record=True),
                                      ('record_view', 'record', 'name'), 'Offline paper'),
                'dt_download_pdf_from_doi': (dict(doi='10.1234/fixture', destination_group_uuid='inbox'),
                                              ('record_view', 'record', 'name'), 'Downloaded PDF'),
                'dt_list_reading_list': ({}, ('items', 0, 'pURL'), 'x-devonthink-item://doc'),
                'dt_add_to_reading_list': (dict(uuid='sheet', title='Budget'), ('ok',), True),
                'dt_refresh_record': (dict(uuid='doc'), ('ok',), True),
                'dt_maintain_database': (dict(op='optimize'), ('ok',), True),
                'dt_manage_indexed_files': (dict(op='consolidate', uuid='doc'), ('transitioned',), True),
                'dt_open_in_ui': (dict(target='tab', uuid='doc'), ('ok',), True),
                'dt_list_workspaces': ({}, ('workspaces',), ['Research']),
                'dt_manage_workspace': (dict(op='save', name='Saved'), ('ok',), True),
            }
            self.assertEqual(set(cases), TOOL_NAMES)
            for tool, (args, path, expected) in cases.items():
                with self.subTest(tool=tool):
                    status, reply = self.dispatcher.dispatch(request('tools/call', modern(
                        name=tool, arguments=args | {'unexpected_argument': True})))
                    self.assertEqual(status, 200)
                    self.assertTrue(reply['result']['isError'])
                    self.assertEqual(json.loads(reply['result']['content'][0]['text'])['error']['code'],
                                     'validation_error')
                    read_only = EXPECTED_HINTS[tool][0]
                    before = state() if read_only else None
                    result = self.call(tool, **args)
                    if read_only:
                        self.assertEqual(state(), before, 'Read-only tool mutated the fixture')
                    data = json.loads(result['content'][0]['text'])
                    actual = data
                    for key in path:
                        actual = actual[key]
                    self.assertEqual(actual, expected)
                    if tool in {'dt_search_records', 'dt_list_records', 'dt_lookup_records', 'dt_get_selection',
                                'dt_get_record_relations', 'dt_read_records'}:
                        self.assertNotIn('resource_links', data)
                        self.assertEqual(len(result['content']), 1)
                    if tool == 'dt_read_records':
                        _, wire = encode_reply(200, {'result': result})
                        self.assertEqual(wire.count('離線筆記'.encode('utf-8')), 2)
                    if tool == 'dt_get_visuals':
                        image, = result['content'][1:]
                        self.assertEqual((image['type'], base64.b64decode(image['data'])), ('image', self.app.doc.thumbnail))
                    if tool == 'dt_resolve_citation':
                        self.assertEqual(self.app.doc.name, 'Revised')
                        self.assertFalse(hasattr(self.app.doc, 'meta_data'))
            self.assertEqual((Path(folder) / 'exported.md').read_text(encoding='utf-8'), '離線筆記')
        self.assertEqual(self.app.records['spare'].parents, [self.app.db.trash_group])
        self.assertEqual(self.app.sheet.cells, [['new cell']])
        self.assertEqual(self.app.doc.tags, ['filed'])
        self.assertEqual(self.app.reading_list[-1]['DNti'], 'Budget')
        self.assertEqual(self.app.workspaces[-1], 'Saved')

    def test_tool_errors_are_single_text_results(self):
        self.app.doc.exclude_from_chat = True
        for tool, args in [('dt_get_record_relations', {'uuid': 'doc'}), ('dt_transcribe_record', {'uuid': 'doc'})]:
            status, reply = self.dispatcher.dispatch(request('tools/call', modern(name=tool, arguments=args)))
            self.assertEqual(status, 200, reply)
            self.assertEqual(tool_error(self, reply['result'])['code'], 'privacy_excluded')

    def test_rule_event_order_and_no_double_firing(self):
        self.app.on_rule = lambda record, event: False  # no matching after-write rule is not a failure
        data = self.data('dt_create_record', items=[{'type': 'markdown'}])
        capture = self.data('dt_capture_url', url='https://example.invalid/clip')
        self.assertEqual(data['failed'], [])
        self.assertEqual(data['automation']['status'], 'submitted_or_no_match')
        self.assertEqual(capture['automation']['status'], 'submitted_or_no_match')
        self.assertEqual(self.app.log, [
            ('create', 'new-1'), ('rule', 'new-1', 'rv01'), ('create', 'new-2'), ('rule', 'new-2', 'rv03'),
        ])  # no synthetic rv02 for web clipping

        self.app.log.clear()
        summary = json.loads(self.call('dt_summarize_highlights', kind='highlights', uuids=['doc'])['content'][0]['text'])
        self.assertTrue(summary['created'])
        self.assertEqual(self.app.log, [('create', 'new-3'), ('native-rule', 'new-3', 'rv01')])

        self.app.log.clear()
        observed = []

        def observe(record, event):
            observed.append((record.name, record.rating, record.tags.copy()))
            return True

        self.app.on_rule = observe
        changes = {'name': 'Retitled', 'rating': 4, 'unread': True}
        updated = self.data('dt_update_records', uuids=['doc'], changes=changes)
        self.assertEqual(updated['succeeded'], [{'uuid': 'doc'}])
        self.data('dt_set_tags', uuids=['doc'], mode='replace', tags=['next'])
        self.assertEqual(self.app.log, [('rule', 'doc', code) for code in ('rv0C', 'rv15', 'rv0E')])
        self.assertEqual(observed, [('Retitled', 4, [])] * 2 + [('Retitled', 4, ['next'])])
        self.app.log.clear()
        self.data('dt_update_records', uuids=['doc'], changes=changes | {'unread': False})
        self.assertFalse(self.app.doc.unread)
        self.assertEqual(self.app.log, [])  # no-op properties and changed unread have no event

    def test_dt3_skips_new_events_and_env_disables_only_automatic_events(self):
        from pydt4.mcp.protocol import create_dispatcher

        legacy = OfflineApp('dt3')
        self.dispatcher = create_dispatcher(app_factory=lambda: legacy, auto_smart_rules=True, include_excluded=False)
        self.assertEqual(json.loads(self.call('dt_list_databases')['content'][0]['text'])['privacy_mode'],
                         'dt3_unsupported')
        data = self.data('dt_update_records', uuids=['doc'], changes={'rating': 4, 'comment': 'note'})
        self.assertEqual(data['succeeded'], [{'uuid': 'doc'}])
        self.data('dt_set_tags', uuids=['doc'], mode='add', tags=['next'])
        self.assertEqual(data['automation']['skipped_dt3_events'], ['rv17', 'rv15'])
        self.assertEqual(legacy.log, [('rule', 'doc', 'rv0E')])
        legacy.log.clear()
        # rv16 has a separate pre-trash path; rv18 has no automatic tool caller.
        outcome = self.dispatcher.context.dispatch_after_write([('doc', ('rv15', 'rv16', 'rv17', 'rv18', 'rv0E'))])
        self.assertEqual(outcome.to_dict()['skipped_dt3_events'], ['rv15', 'rv16', 'rv17', 'rv18'])
        self.assertEqual(legacy.log, [('rule', 'doc', 'rv0E')])
        legacy.log.clear()
        trashed = self.data('dt_trash_records', uuids=['doc'])
        self.assertEqual(trashed['outcomes'][0]['write'], 'committed')
        self.assertEqual(legacy.log, [('move', 'doc', 'trash')])

        with patch.dict(os.environ, {'PYDT4_MCP_DISABLE_SMART_RULES': '1'}):
            self.dispatcher = create_dispatcher(app_factory=lambda: self.app, auto_smart_rules=None, include_excluded=False)
            data = self.data('dt_update_records', uuids=['doc'], changes={'name': 'No auto hook'})
            self.assertEqual(data['automation']['status'], 'disabled')
            self.assertEqual(self.app.doc.name, 'No auto hook')
            self.assertEqual(self.app.log, [])
            self.data('dt_run_automation', kind='event', target='rename event', uuids=['doc'])
            self.assertEqual(self.app.log, [('rule', 'doc', 'rv0C')])

    def test_post_rule_visibility_suppresses_created_and_selected_update_records(self):
        private = self.app.record('private-parent', 'Private', kind='group', exclude_from_chat=True)
        selected = self.app.record('selected-for-update', 'Selected', parent=self.app.incoming_group)

        def hide(record, event):
            self.app.place(record, private)
            return True

        self.app.on_rule = hide
        created = self.call('dt_create_record', items=[{'type': 'markdown', 'name': 'Secret creation'}])

        updated = self.call('dt_update_records', uuids=[selected.uuid], changes={'name': 'Secret update'})
        self.assertEqual(self.app.records['new-1'].parents, [private])
        self.assertEqual(selected.parents, [private])
        self.assertEqual(selected.name, 'Secret update')
        self.assertEqual(self.app.log, [
            ('create', 'new-1'), ('rule', 'new-1', 'rv01'), ('rule', selected.uuid, 'rv0C'),
        ])
        self.assertEqual(created['structuredContent']['succeeded'], [{'index': 0, 'uuid': None}])
        self.assertEqual(updated['structuredContent']['succeeded'], [{'uuid': selected.uuid}])
        for result in (created, updated):
            self.assertEqual(result['structuredContent']['failed'], [])
            self.assertEqual([item['type'] for item in result['content']], ['text'])
            wire = json.dumps(result)
            for secret in ('new-1', private.uuid, 'Secret creation', 'Secret update', 'x-devonthink-item://'):
                self.assertNotIn(secret, wire)

    def test_before_trashing_can_commit_abort_or_be_handled_by_rule(self):
        from pydt4 import AppleEventError

        private = self.app.record('private', 'Private', kind='group', exclude_from_chat=True)
        for mode, expected in (
            ('accept', 'committed'), ('false', 'aborted_before_trash'), ('error', 'aborted_before_trash'),
            ('handled', 'handled_or_moved_by_rule'), ('excluded', 'handled_or_moved_by_rule'),
        ):
            with self.subTest(mode=mode):
                record = self.app.record(f'trash-{mode}', f'Test {mode}', parent=self.app.incoming_group)
                self.app.log.clear()

                def before_trashing(rec, event):
                    self.assertIs(rec, record)
                    self.assertEqual(event, 'rv16')
                    self.assertEqual(rec.parents, [self.app.incoming_group])
                    if mode == 'error':
                        raise AppleEventError(-1708)
                    if mode in {'handled', 'excluded'}:
                        self.app.place(rec, self.app.db.trash_group if mode == 'handled' else private)
                    return mode != 'false'

                self.app.on_rule = before_trashing
                data = self.data('dt_trash_records', uuids=[record.uuid])
                outcome, = data['outcomes']
                self.assertEqual(outcome['write'], expected)
                log = [('rule', record.uuid, 'rv16')]
                if mode == 'accept':
                    log.append(('move', record.uuid, 'trash'))
                self.assertEqual(self.app.log, log)
                self.assertEqual(record.parents, [self.app.db.trash_group if mode in {'accept', 'handled'}
                                                  else private if mode == 'excluded' else self.app.incoming_group])
                if mode in {'false', 'error'}:
                    self.assertEqual(outcome['error']['code'], 'apple_event_error')
                else:
                    self.assertIsNone(outcome['error'])

    def test_apple_event_timeout_halts_later_hooks_without_undoing_writes(self):
        from pydt4 import AppleEventTimeoutError

        def timeout(record, event):
            raise AppleEventTimeoutError(-1712)

        self.app.on_rule = timeout
        data = self.data('dt_update_records', uuids=['doc', 'sheet'], changes={'name': 'Renamed', 'rating': 3})
        self.assertEqual(self.app.log, [('rule', 'doc', 'rv0C')])  # no further hooks
        self.assertEqual(data['failed'], [])
        self.assertEqual(data['succeeded'], [{'uuid': 'doc'}, {'uuid': 'sheet'}])
        self.assertEqual([self.app.doc.name, self.app.sheet.name], ['Renamed', 'Renamed'])
        automation = data['automation']
        self.assertTrue(data['halted_on_timeout'])
        self.assertEqual((automation['status'], automation['attempted_calls']), ('timed_out_unknown', 1))
        self.assertEqual([error['code'] for error in automation['errors']], ['timeout'])

    def test_exact_dt4_command_disposition(self):
        from pydt4 import TerminologyProfile

        self.assertEqual(sum(len(group.split()) for group in _DISPOSITION_GROUPS.values()), len(DISPOSITION),
                         'duplicate disposition entries')
        self.assertEqual(set(DISPOSITION), set(TerminologyProfile('dt4').commands))
        tool_owned = {name: owner for name, owner in DISPOSITION.items() if not owner.startswith('excluded:')}
        self.assertEqual((len(DISPOSITION), len(tool_owned), len(set(tool_owned.values()))), (150, 76, 47))
        self.assertLessEqual(set(tool_owned.values()), TOOL_NAMES)
        # SHA-256 of the sorted compact JSON command-to-owner map in contract section 4.
        # Changing a primary owner or exclusion reason must change this value even if the keys stay the same.
        inventory = json.dumps(DISPOSITION, sort_keys=True, separators=(',', ':')).encode('utf-8')
        self.assertEqual(hashlib.sha256(inventory).hexdigest(),
                         '38d77064a1b7260f7c1e86ecb1b976f592fd84b705fc513dd954c1bcc5360f8c')


# Discovery runs the outer packaging/transport tests only. The subprocess runs the
# same file as __main__ to select the inner suite, not another round of wheel builds.
def load_tests(loader, tests, pattern):
    return loader.loadTestsFromTestCase(WheelE2E)


if __name__ == '__main__':
    unittest.main(defaultTest='InstalledWheelBehavior')
