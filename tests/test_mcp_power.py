import base64
import json
import plistlib
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, create_autospec, patch

from pydt4 import AppleEventTimeoutError, EnumValue, TerminologyProfile
from pydt4.aevent import AERecord, pack, unpack
from pydt4.config import AutomationConfig
from pydt4.mcp.context import MCPContext
from pydt4.mcp.protocol import StatelessDispatcher, ToolRegistry
from pydt4.models import Record
from test_mcp_core import FakeApp
from test_suites_and_properties import client, event_code, rule_action, rule_data


class RecordCollection(list):
    def __getitem__(self, key):
        if key == 'uuid':
            return [rec.uuid for rec in self]
        return super().__getitem__(key)

    def whose(self, predicate):
        self.assert_exclusion_filter(predicate)
        return {'uuid': [rec.uuid for rec in self if rec.exclude_from_chat is True]}

    @staticmethod
    def assert_exclusion_filter(predicate):
        desc = predicate.desc
        assert unpack(desc.param('obj1').param('seld')) == EnumValue('DTxi')
        assert unpack(desc.param('obj2')) is True


class FixtureApp(FakeApp, AutomationConfig):
    def __init__(self):
        super().__init__()
        for name in ('contents', 'parents', 'tag_groups', 'smart_groups'):
            setattr(self.db, name, RecordCollection(getattr(self.db, name)))

    def _support_root(self, support_dir):
        return self.root / 'support'

    def _automation_root(self, scope, support_dir, scripts_dir, bundled_scripts_dir):
        return super()._automation_root(scope, support_dir, self.root / 'scripts', self.root / 'bundled')


class PowerTests(unittest.TestCase):
    def setUp(self):
        self.app = FixtureApp()
        self.sdk, self.events, _ = client('dt4')
        self.app._bridge = self.sdk._bridge
        self.registry = ToolRegistry()
        self.doc = self.app.record('doc', parent=self.app.incoming_group)

    def call(self, tool, **args):
        dispatcher = StatelessDispatcher(MCPContext(self.app, auto_smart_rules=True,
                                                   include_excluded=getattr(self, 'include_excluded', False)),
                                         self.registry)
        _, reply = dispatcher.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {
            'name': 'dt_' + tool, 'arguments': args,
        }})
        return reply

    def result(self, tool, **args):
        reply = self.call(tool, **args)
        self.assertIn('result', reply, reply)
        self.assertFalse(reply['result']['isError'], reply)
        result = reply['result']
        data = json.loads(result['content'][0]['text'])
        self.assertEqual(result['structuredContent'], data)
        return data

    def error(self, code, tool, **args):
        reply = self.call(tool, **args)
        if isinstance(code, int):
            self.assertEqual(reply['error']['code'], code, reply)
            return
        self.assertTrue(reply['result']['isError'], reply)
        self.assertNotIn('structuredContent', reply['result'])
        error = json.loads(reply['result']['content'][0]['text'])['error']
        self.assertEqual(error['code'], code, reply)
        return error

    def stub(self, method, *, returns=None, side_effect=None):
        stub = create_autospec(getattr(self.sdk, method), return_value=returns, side_effect=side_effect)
        setattr(self.app, method, stub)
        return stub

    def exclude_db(self):
        self.app.databases.append(SimpleNamespace(uuid='private-db', name='Private', exclude_from_chat=True))

    def fixtures(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.app.root = Path(temp.name).resolve()
        for name in ('scripts', 'bundled', 'support/Templates.noindex'):
            (self.app.root / name).mkdir(parents=True)
        return self.app.root

    def compile(self, relative, source):
        destination = self.app.root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(['/usr/bin/osacompile', '-o', str(destination), '-e', source],
                       cwd=self.app.root, check=True, capture_output=True, text=True)

    def test_registry_and_flat_input_constraints(self):
        tools = {tool['name']: tool for tool in self.registry.list_tools()}
        self.assertEqual(len(tools), 61)
        self.assertTrue(all('outputSchema' in tool for tool in tools.values()))
        self.assertTrue(tools['dt_list_automation']['annotations']['readOnlyHint'])
        self.assertTrue(tools['dt_run_automation']['annotations']['destructiveHint'])
        self.assertIn('search predicates and location', tools['dt_run_automation']['description'])
        for tool, args in (
            ('read_sheet', dict(uuid='sheet', row=0, column_index=1)),
            ('run_automation', dict(kind='rule', target='', uuids=['doc'])),
            ('run_automation', dict(kind='batch', target='test', uuids=[])),
            ('run_automation', dict(kind='event', uuids=['doc'])),
            ('import_template', dict(template_path='static.md')),
            ('add_to_reading_list', dict(uuid='doc', url='https://example.test')),
            ('maintain_database', dict(op='synchronize', database='db', uuid='doc')),
            ('open_in_ui', dict(target='tab', uuid='doc', force=True)),
            ('list_workspaces', dict(name='unexpected')),
        ):
            with self.subTest(tool=tool, args=args):
                self.error('validation_error', tool, **args)
        self.error('validation_error', 'maintain_database', op='compress', to='relative/archive.zip')
        self.error('validation_error', 'manage_indexed_files', op='deconsolidate', uuid='doc', to='relative/dir')
        self.assertEqual(self.app.log, [])
        self.stub('refresh_record', returns=EnumValue('msng'))
        self.assertEqual(self.result('refresh_record', uuid='doc'), {'ok': False})

    def test_sheets_read_by_uuid_and_use_only_targeted_writes(self):
        sheet = self.app.record('sheet', record_type='sheet')
        sheet.columns, sheet.cells = ['Fruit', 'Count'], [['Orange', EnumValue('msng')], ['Pear', 2], ['Plum']]
        get = self.stub('get_cell', returns='native cell')
        cases = [('set_cell', dict(column_name='Count', row=2.0, to='9'), dict(column='Count', row=2, to='9')),
                 ('add_row', dict(cells=['Banana', '3']), dict(cells=['Banana', '3'])),
                 ('delete_row', dict(position=2), dict(position=2))]
        for version in ('dt3', 'dt4'):
            self.app.terminology = TerminologyProfile(version)
            page = self.result('read_sheet', uuid='sheet', offset=1, limit=1)
            self.assertEqual(page, {'columns': sheet.columns, 'rows': [['Pear', '2']], 'total_rows': 3, 'cell': None})
            column = self.result('read_sheet', uuid='sheet', column_name='Count')
            self.assertEqual(column['rows'], [[''], ['2'], ['']])
            for address, native_column in (('column_index', 2), ('column_name', 'Count')):
                value = '2' if version == 'dt3' else 'native cell'
                saved_cells = sheet.cells
                if version == 'dt4':
                    del sheet.cells  # Verify DT4 single-cell read does not touch full sheet.cells matrix
                try:
                    cell = self.result('read_sheet', uuid='sheet', row=2, **{address: native_column})
                finally:
                    sheet.cells = saved_cells
                self.assertEqual((cell['cell'], cell['rows']), (value, [[value]]))
                if version == 'dt3':
                    get.assert_not_called()
                else:
                    get.assert_called_with(target=sheet, column=native_column, row=2)
                    self.assertIsNone(cell['total_rows'])
            for op, wire, native in cases:
                command = self.stub(op, returns=True)
                if version == 'dt3':
                    self.error('unsupported_dt3', 'edit_sheet', op=op, uuid='sheet', **wire)
                    command.assert_not_called()
                else:
                    self.assertEqual(self.result('edit_sheet', op=op, uuid='sheet', **wire), {'ok': True})
                    command.assert_called_once_with(target=sheet, **native)
        for params in (dict(row=4), dict(column_name='unknown'), dict(column_index=3), dict(column_index=1, column_name='Fruit')):
            self.error('validation_error', 'read_sheet', uuid='sheet', **params)
        self.error('validation_error', 'edit_sheet', op='add_row', uuid='sheet', cells=['Banana'], row=1)
        self.error('invalid_target', 'read_sheet', uuid='doc')
        sheet.exclude_from_chat = True
        self.error('privacy_excluded', 'read_sheet', uuid='sheet')

    def test_empty_sheet_returns_arrays_for_both_missing_representations(self):
        sheet = self.app.record('empty-sheet', record_type='sheet')
        for missing in (EnumValue('msng'), None):
            sheet.cells = sheet.columns = missing
            with self.subTest(missing=missing):
                self.assertEqual(self.result('read_sheet', uuid=sheet.uuid),
                                 {'columns': [], 'rows': [], 'total_rows': 0, 'cell': None})

    def test_list_configurations_preserves_compact_and_decoded_details(self):
        root = self.fixtures() / 'support'
        details = {'nested': [plistlib.UID(7), None, 'control \x01', b'\x00\xff']}
        payload = plistlib.dumps(details, fmt=plistlib.FMT_BINARY)
        actions = rule_data(rule_action(49, text=payload, identifier='plain identifier', native=False), native=False)
        for filename, key, loader in [('SmartRules', 'rules', 'smart_rules'),
                                      ('BatchProcessing', 'batch_configurations', 'batch_configurations')]:
            (root / f'{filename}.plist').write_bytes(plistlib.dumps([
                {'Name': 'Active', 'SmartGroup': actions},
                {'Name': 'Disabled', 'Enabled': False, 'Children': [{'Name': 'Hidden', 'SmartGroup': actions}]},
            ]))
            compact, = self.result('list_automation', kinds=[key])[key]
            self.assertNotIn('action_details', compact)
            decoded = getattr(self.app, loader)(include_details=True, include_disabled=True)
            with patch.object(self.app, loader, return_value=decoded):
                listed = self.result('list_automation', kinds=[key], include_details=True, include_disabled=True)
            active, disabled = listed[key]
            detail, = active['action_details']
            prefix, encoded = detail['text'].split(':', 1)
            self.assertEqual(prefix, 'bplist-base64')
            self.assertEqual(plistlib.loads(base64.b64decode(encoded, validate=True)), details)
            self.assertEqual(detail['identifier'], 'plain identifier')
            self.assertEqual(decoded[0]['action_details'][0]['text'], details)
            self.assertIs(disabled['effective_enabled'], False)
        self.stub('imprinter_configuration_names', returns=['Stamp'])
        self.assertEqual(self.result('list_automation', kinds=['imprinters'])['imprinters'], ['Stamp'])
        from pydt4.aevent import make_apple_event_error
        with patch.object(self.app, 'imprinter_configuration_names', side_effect=make_apple_event_error(-4)):
            degraded = self.result('list_automation', kinds=['imprinters'])
        self.assertEqual(degraded['imprinters'], [])
        self.assertEqual(degraded['capability_notes'], ['imprinters is unavailable on the active DEVONthink edition'])
        with patch.object(self.app, 'imprinter_configuration_names', side_effect=make_apple_event_error(-1708)):
            self.error('apple_event_error', 'list_automation', kinds=['imprinters'])
        self.app.terminology = TerminologyProfile('dt3')
        loader = self.stub('batch_configurations')
        result = self.result('list_automation', kinds=['batch_configurations'])
        self.assertEqual(result['batch_configurations'], [])
        self.assertEqual(result['capability_notes'], ['batch_configurations is unavailable on DEVONthink 3'])
        self.error('unsupported_dt3', 'run_automation', kind='batch', target='Chosen', uuids=['doc'])
        loader.assert_not_called()

    def test_chat_research_scopes_native_sources_and_projects_typed_hits(self):
        app, events, replies = client('dt4')
        self.app.perform_chat_research = app.perform_chat_research
        self.app.record('private', record_type='group', excluded=True)
        self.error('privacy_excluded', 'chat_research', query='fixture')
        self.assertEqual(events, [])
        hidden = pack(AERecord(pURL='x-devonthink-item://private', DNtc='private text')).coerce('CHrr')
        public = pack(AERecord(DNti='Title', pURL='https://example.test', CHat='Author',
                               CHas='long abstract', DNtc='中文正文')).coerce('CHrr')
        replies.append(pack([hidden, public]))
        data = self.result('chat_research', query='fixture', sources=['pubmed', 'wikipedia', 'arxiv'],
                           maximum_results=2, max_chars_per_hit=3)
        self.assertEqual(data, {'hits': [{'title': 'Title', 'url': 'https://example.test', 'authors': 'Author',
                                          'abstract': 'lon', 'text': '中文正', 'truncated': True}]})
        event, = events
        self.assertEqual(event_code(event), ('DTpa', 'cdaf'))
        self.assertEqual(unpack(event.param('DTrs')), ['PubMed', 'Wikipedia', 'arXiv'])
        self.assertEqual(unpack(event.param('DTmr')), 2)
        self.app.terminology = TerminologyProfile('dt3')
        self.error('unsupported_dt3', 'chat_research', query='fixture', sources=['web'])
        self.assertEqual(len(events), 1)

    def test_chat_model_capabilities_from_native_records_and_missing_replies(self):
        app, events, replies = client('dt4')
        context = MCPContext(app)
        dispatcher = StatelessDispatcher(context, self.registry)

        def list_models(**args):
            _, reply = dispatcher.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {
                'name': 'dt_list_chat_models', 'arguments': args,
            }})
            self.assertIn('result', reply, reply)
            result = reply['result']
            self.assertFalse(result['isError'], reply)
            data = result['structuredContent']
            self.assertEqual(json.loads(result['content'][0]['text']), data)
            return data

        replies.extend([pack(EnumValue('CGPT')), pack('current'), pack(['model', 'unknown']),
                        pack(AERecord(CHcw=32768, CHds=True, CHvi=False, DTtn=True, DTtl=False)).coerce('CHmc'),
                        pack(None)])
        data = list_models(engine='Ollama', include_capabilities=True)
        self.assertEqual(data, {'current_engine': 'CGPT', 'current_model': 'current', 'engines': [{
            'engine': 'OLMA', 'models': ['model', 'unknown'], 'capabilities': [
                dict(model='model', context_window=32768, deep_search=True, vision=False, thinking=True, tool_calls=False),
                dict(model='unknown', context_window=None, deep_search=None, vision=None, thinking=None, tool_calls=None),
            ],
        }]})
        self.assertEqual(unpack(events[2].param('----')), EnumValue('OLMA'))
        self.assertEqual([unpack(event.param('DTmd')) for event in events[3:]], ['model', 'unknown'])
        replies.extend([pack(EnumValue('msng')), pack(None)])
        self.assertEqual(list_models(), {'current_engine': None, 'current_model': None, 'engines': []})
        self.assertEqual(len(events), 7)
        self.app.terminology = TerminologyProfile('dt3')
        self.error('unsupported_dt3', 'list_chat_models', engine='Ollama')

    def test_named_preflight_blocks_disabled_duplicate_and_risky_actions(self):
        for kind, loader, method in (
            ('rule', 'smart_rules', 'perform_rule'),
            ('batch', 'batch_configurations', 'perform_batch_configuration'),
        ):
            good = dict(name='Chosen', effective_enabled=True, risk_known=True, flags={'interactive': False})
            disabled = dict(good, effective_enabled=False)
            risky = dict(good, risk_known=False, flags={'interactive': True})
            execute = self.stub(method, returns=True)
            load = self.stub(loader)
            args = dict(kind=kind, uuids=['doc'], target='Chosen')
            for entries in ([], [disabled], [good, disabled], [good, good]):
                load.return_value = entries
                self.error('invalid_target', 'run_automation', **args)
                load.assert_called_with(include_disabled=True)
            load.return_value = [risky]
            for flags in ({}, {'allow_unknown_risk': True}, {'allow_interactive': True}):
                self.error('interactive_blocked', 'run_automation', **args, **flags)
            execute.assert_not_called()
            self.assertEqual(self.result('run_automation', **args, allow_interactive=True,
                                         allow_unknown_risk=True)['succeeded'][0]['uuid'], 'doc')
            if kind == 'rule':
                execute.assert_called_once_with(name='Chosen', record=self.doc)
            else:
                execute.assert_called_once_with('Chosen', record=self.doc)
        self.assertFalse([entry for entry in self.app.log if entry[0] == 'rule'])

    def test_explicit_event_rechecks_each_target_and_stops_on_timeout(self):
        for uuid in ('newly-hidden', 'slow', 'never'):
            self.app.record(uuid)

        def run(rec, event):
            if rec.uuid == 'doc':
                self.app.records['newly-hidden'].exclude_from_chat = True
                rec.exclude_from_chat = True
                return False  # a concrete event can have no matching rules
            raise AppleEventTimeoutError(-1712)

        self.app.rule = run
        for trigger in ('rv00', 'no event'):
            self.error('validation_error', 'run_automation', kind='event', target=trigger, uuids=['doc'])
        error = self.error('validation_error', 'run_automation', kind='event', target='not-an-event', uuids=['doc'])
        self.assertIn('creation event', error['message'])
        data = self.result('run_automation', kind='event', target='creation event',
                           uuids=['doc', 'newly-hidden', 'slow', 'never'])
        self.assertEqual(self.app.log, [('get', 'doc'), ('rule', 'doc', 'rv01'), ('get', 'newly-hidden'),
                                        ('get', 'slow'), ('rule', 'slow', 'rv01')])
        self.assertEqual(data['succeeded'], [{'uuid': 'doc', 'result': False}])
        self.assertIs(data['succeeded'][0]['result'], False)
        self.assertEqual([(e['uuid'], e['code']) for e in data['failed']],
                         [('newly-hidden', 'privacy_excluded'), ('slow', 'timeout')])
        self.assertTrue(data['partial'])
        self.assertTrue(data['halted_on_timeout'])
        self.assertEqual(data['automation']['attempted_calls'], 2)
        self.assertEqual(data['automation']['status'], 'timed_out_unknown')

    def test_compiled_scripts_inventory_inspection_run_and_native_subroutine(self):
        self.fixtures()
        relative = 'Script Output/Echo 日本.scpt'
        self.compile(f'scripts/{relative}', '''on run
    return "standalone"
end run
on scriptOutput(theRecord, theInput)
    return {theRecord is missing value, theInput}
end scriptOutput
on performReminder(theRecord)
    error "native fixture" number 14534
end performReminder
on modalFixture()
    display alert "not executed"
end modalFixture''')
        inventory = self.result('list_automation', kinds=['scripts', 'templates'], include_bundled_scripts=False)
        self.assertEqual(inventory['scripts'][0]['relative_path'], relative)
        inspect = self.result('inspect_script', relative_path=relative)
        self.assertIn('native fixture', inspect['source'])
        self.assertEqual(inspect['handlers'], ['run', 'scriptOutput', 'performReminder'])
        self.assertTrue(inspect['interactive_ui'])
        args = {'relative_path': relative}
        self.error('interactive_blocked', 'run_script', **args)
        self.exclude_db()
        self.error('privacy_excluded', 'run_script', **args, entrypoint='run', allow_interactive=True)
        value = [False, 'line\n日本', {'quote': '"'}]
        data = self.result('run_script', **args, script_input=value, allow_interactive=True)
        self.assertEqual(data, {'records': [], 'result': [True, value]})
        error = self.error('apple_event_error', 'run_script', **args, entrypoint='perform_reminder',
                           allow_interactive=True)
        self.assertEqual(error['details']['apple_event_code'], 14534)
        self.include_excluded = True
        self.assertEqual(self.result('run_script', **args, entrypoint='run', allow_interactive=True)['result'],
                         'standalone')
        self.error('validation_error', 'inspect_script', relative_path='../outside.scpt')
        self.assertEqual(self.events, [])  # real OSA execution, no live DEVONthink calls

    def test_jxa_source_handlers_and_ui_inspection_without_execution(self):
        root = self.fixtures() / 'bundled'
        relative = 'Fixture.js'
        source = '''// function run() { app.displayDialog("ignored"); }
/* function performReminder() { app.chooseFolder(); } */
function scriptoutput(theRecord, theInput) {
    const a = 'app.chooseFile()';
    const b = "function run() { app.displayAlert() }";
    const c = `app.selectGroup()`;
    return "日本";
}
function performSmartRule(records) {}
function enterName() {} // a declaration, not a call
'''
        (root / relative).write_text(source, encoding='utf-8')
        inventory = {'kinds': ['scripts', 'templates']}
        self.assertEqual(self.result('list_automation', **inventory, include_bundled_scripts=False)['scripts'], [])
        self.assertEqual(self.result('list_automation', **inventory)['scripts'][0]['format'], 'jxa')
        inspect = dict(relative_path=relative, kind='script', scope='bundled_scripts')
        self.assertEqual(self.result('inspect_script', **inspect), {
            'source': source, 'handlers': ['performSmartRule', 'scriptOutput'], 'interactive_ui': False,
        })
        self.error('invalid_target', 'run_script', relative_path=relative,
                   scope='bundled_scripts', entrypoint='script_output')
        (root / 'Modal.jxa').write_text('function run() { return Application.currentApplication()'
                                        '.displayDialog /* fixture */ ("modal"); }\n'
                                        'function performreminder(record) {}', encoding='utf-8')
        modal = self.result('inspect_script', **(inspect | {'relative_path': 'Modal.jxa'}))
        self.assertEqual(modal['handlers'], ['run', 'performReminder'])
        self.assertTrue(modal['interactive_ui'])
        self.assertEqual(self.events, [])

    def test_record_handler_authorizes_inputs_and_projects_nested_script_results(self):
        self.fixtures()
        relative = 'Rule.applescript'
        (self.app.root / 'scripts' / relative).write_text(
            'on performSmartRule(theRecords)\n    return theRecords\nend performSmartRule', encoding='utf-8')
        self.exclude_db()  # a record handler need not inspect the active database
        hidden = self.app.record('secret', excluded=True)
        public = self.app.record('public')
        hidden_ref, public_ref = Mock(spec=Record, uuid=hidden.uuid), Mock(spec=Record, uuid=public.uuid)

        def run(*args, **kwargs):
            self.doc.exclude_from_chat = True
            return {'nested': [hidden_ref, {'returned': public_ref}], 'record': hidden_ref, 'scalar': None}

        command = self.stub('run_automation_script', side_effect=run)
        args = dict(relative_path=relative, entrypoint='perform_smart_rule')
        self.error('privacy_excluded', 'run_script', **args, uuids=['doc', 'secret'])
        command.assert_not_called()
        reply = self.call('run_script', **args, uuids=['doc'])['result']
        command.assert_called_once_with(relative, scope='user_scripts', entrypoint='perform_smart_rule',
                                        record_uuids=['doc'], script_input=None)
        data = reply['structuredContent']
        self.assertEqual(data, json.loads(reply['content'][0]['text']))
        self.assertEqual(data['records'][0]['visibility'], 'unavailable_or_excluded')
        self.assertEqual(data['result']['nested'][0]['returned']['uuid'], 'public')
        self.assertIsNone(data['result']['record'])
        self.assertIsNone(data['result']['scalar'])
        self.assertNotIn('secret', json.dumps(reply))
        self.assertEqual(len(reply['content']), 1)

    def test_unified_static_and_compiled_scripted_templates(self):
        root = self.fixtures() / 'support/Templates.noindex'
        (root / 'Static.md').write_text('fixture', encoding='utf-8')
        scripted = 'Scripted 日本.templatescriptd'
        self.compile(f'support/Templates.noindex/{scripted}/Contents/Resources/Scripts/main.scpt', '''on run
    return {"compiled template", 42}
end run
on modalFixture()
    display dialog "not executed"
end modalFixture''')
        inventory = self.result('list_automation', kinds=['scripts', 'templates'])
        self.assertEqual({t['kind'] for t in inventory['templates']}, {'static_template', 'scripted_template'})
        self.assertTrue(self.result('inspect_script', kind='template',
                                    relative_path=scripted)['interactive_ui'])
        args = dict(destination_group_uuid='incoming')
        self.error('interactive_blocked', 'import_template', **args, template_path=scripted)
        self.exclude_db()
        self.error('privacy_excluded', 'import_template', **args, template_path=scripted, allow_interactive=True)
        self.include_excluded = True
        self.assertEqual(self.result('import_template', **args, template_path=scripted, allow_interactive=True),
                         {'kind': 'scripted_template', 'result': ['compiled template', 42], 'record_view': None,
                          'automation': {'mode': 'disabled', 'status': 'not_applicable', 'attempted_calls': 0,
                                         'skipped_dt3_events': [], 'skipped_over_cap': 0, 'errors': []}})
        self.include_excluded = False
        self.app.databases.pop()
        hidden = self.app.record('script-private', excluded=True)
        ref = Mock(spec=Record, uuid=hidden.uuid)
        template_args = dict(args, template_path=scripted, allow_interactive=True)
        with patch.object(self.app, 'instantiate_template', return_value={
            'kind': 'scripted_template', 'record': ref, 'script_result': ref,
        }):
            reply = self.call('import_template', **template_args)['result']
            self.assertFalse(reply['isError'])
            self.assertEqual(reply['structuredContent'], json.loads(reply['content'][0]['text']))
            self.assertIsNone(reply['structuredContent']['result'])
            self.assertIsNone(reply['structuredContent']['record_view'])
            self.assertNotIn(hidden.uuid, json.dumps(reply))
        created = self.app.record('created-private', parent=self.app.incoming_group)
        import_command = self.stub('import_template', returns=created)

        def on_import(rec, event):
            rec.exclude_from_chat = True
            return True

        self.app.rule = on_import
        reply = self.call('import_template', **args, template_path='Static.md')['result']
        import_command.assert_called_once_with(root / 'Static.md', to=self.app.incoming_group)
        self.assertIn(('rule', created.uuid, 'rv02'), self.app.log)
        self.assertEqual(reply['structuredContent'], json.loads(reply['content'][0]['text']))
        self.assertEqual(reply['structuredContent']['record_view']['visibility'], 'unavailable_or_excluded')
        self.assertNotIn(created.uuid, json.dumps(reply))
        import_command.return_value = self.app.incoming_group
        self.app.log.clear()
        self.assertEqual(self.result('import_template', **args, template_path='Static.md')['record_view']['record']['uuid'], 'incoming')
        self.assertFalse([e for e in self.app.log if e[0] == 'rule'])
        self.assertEqual(self.events, [])

    def test_reading_list_checks_native_item_links_and_url_matches(self):
        hidden_group = self.app.record('private-group', record_type='group', excluded=True)
        hidden = self.app.record('private-child', parent=hidden_group)
        private_url, web_url = 'https://example.test/private', 'https://example.test/public'
        stamp = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.app.reading_list = [
            {'pURL': 'x-devonthink-item://%64oc?page=2', 'DNti': 'Document', 'ldt ': stamp},
            {'pURL': 'x-devonthink-item://missing'}, {'pURL': 'x-devonthink-item://private-child'},
            {'pURL': private_url}, {'pURL': web_url},
        ]
        other_db = SimpleNamespace(uuid='other', name='Other', exclude_from_chat=True)
        other_hidden = self.app.record('other-private', db=other_db)
        self.app.databases.append(other_db)
        self.app.reading_list.append({'pURL': 'https://example.test/other'})
        by_db_and_url = {('db', private_url): [self.doc, hidden],
                         ('other', 'https://example.test/other'): [other_hidden]}
        lookup = self.stub('lookup_url', side_effect=lambda url, in_: by_db_and_url.get((in_.uuid, url), []))
        result = self.result('list_reading_list')['items']
        self.assertEqual(result, [{'pURL': 'x-devonthink-item://%64oc?page=2', 'DNti': 'Document',
                                  'ldt ': '2026-01-01T00:00:00+00:00'}, {'pURL': web_url}])
        lookup.assert_any_call('https://example.test/other', in_=other_db)
        lookup.reset_mock()
        # When all open databases contain no excluded content, web URLs skip lookup_url completely.
        hidden_group.exclude_from_chat = False
        other_db.exclude_from_chat = False
        other_db.contents = other_db.parents = other_db.tag_groups = other_db.smart_groups = RecordCollection()
        clean_items = self.result('list_reading_list')['items']
        self.assertEqual(len(clean_items), 5)
        lookup.assert_not_called()
        hidden_group.exclude_from_chat = True
        other_db.exclude_from_chat = True
        self.include_excluded = True
        self.assertEqual(len(self.result('list_reading_list')['items']), 5)
        self.include_excluded = False
        self.app.terminology = TerminologyProfile('dt3')
        self.assertEqual(len(self.result('list_reading_list')['items']), 5)
        lookup.assert_not_called()

    def test_reading_list_mutations_use_exact_signatures(self):
        add = self.stub('add_item_to_reading_list', returns=True)
        refresh = self.stub('refresh_record', returns=True)
        self.stub('lookup_url', returns=[])
        self.result('add_to_reading_list', uuid='doc', title='Sample')
        add.assert_called_once_with(record=self.doc, title='Sample')
        url = 'https://example.test/feed'
        self.result('add_to_reading_list', url=url)
        add.assert_called_with(url=url, title=None)
        self.result('refresh_record', uuid='doc')
        refresh.assert_called_once_with(record=self.doc)
        self.doc.exclude_from_chat = True
        self.error('privacy_excluded', 'refresh_record', uuid='doc')
        self.error('privacy_excluded', 'add_to_reading_list', uuid='doc')

    def test_database_targeting_uses_selector_and_matches_exact_signatures(self):
        for op, method in [('synchronize', 'synchronize'), ('optimize', 'optimize_database')]:
            operation = self.stub(method, returns=True)
            self.assertEqual(self.result('maintain_database', op=op, database='Documents'), {'ok': True})
            operation.assert_called_once_with(database=self.app.db)
        for mode, method, count in [('quick', 'verify_database', 2), ('integrity', 'verify_data_integrity', 3)]:
            operation = self.stub(method, returns=count)
            self.assertEqual(self.result('verify_database', mode=mode, database='Documents'),
                             {'database_uuid': 'db', 'mode': mode, 'invalid_count': count})
            operation.assert_called_once_with(database=self.app.db)
        self.result('maintain_database', op='synchronize', uuid='doc')
        self.app.synchronize.assert_called_with(record=self.doc)
        self.app.db.exclude_from_chat = True
        self.error('privacy_excluded', 'maintain_database', op='synchronize', database='db')
        self.assertEqual(self.app.synchronize.call_count, 2)

    def test_reindex_dispatches_only_on_confirmed_indexed_transitions(self):
        def change(ok, indexed):
            def command(*, record, to=None):
                record.indexed = indexed
                return ok
            return command

        for method, old, new, event in (('consolidate', True, False, 'rv08'),
                                       ('deconsolidate', False, True, 'rv09')):
            initial = {'op': method, 'uuid': 'doc'}
            if new:
                initial['to'] = '/tmp/fixture'
            for start, stop, ok, transitions in ((old, old, True, False), (old, new, False, False),
                                                 (new, new, True, False), (old, new, True, True)):
                with self.subTest(method=method, start=start, stop=stop, ok=ok):
                    self.app.log.clear()
                    self.doc.indexed = start
                    native = self.stub(method, side_effect=change(ok, stop))
                    data = self.result('manage_indexed_files', **initial)
                    self.assertEqual(data['transitioned'], transitions)
                    self.assertEqual([entry for entry in self.app.log if entry[0] == 'rule'],
                                     [('rule', 'doc', event)] if transitions else [])
                    native.assert_called_once_with(record=self.doc, **({'to': initial['to']} if new else {}))

    def test_compression_requires_all_records_in_scope(self):
        group = self.app.record('group', record_type='group', parent=self.app.db.root)
        nested = self.app.record('nested', record_type='group', parent=group)
        hidden = self.app.record('hidden', parent=nested, excluded=True)
        db = self.app.db
        db.root.children.append(group)
        group.children, nested.children = [nested], [hidden]
        archive = self.stub('compress_database', returns=True)
        archive_args = dict(op='compress', to='/tmp/archive.zip')
        self.error('privacy_excluded', 'maintain_database', **archive_args)
        self.include_excluded = True
        self.error('privacy_excluded', 'maintain_database', **archive_args)
        self.include_excluded = False
        hidden.exclude_from_chat = False
        archive.assert_not_called()
        self.app.log.clear()
        self.result('maintain_database', **archive_args)
        self.assertCountEqual(self.app.log, [('get', uuid) for uuid in self.app.records])
        archive.assert_called_once_with(database=db, to='/tmp/archive.zip')

    def test_unscoped_calls_reject_separately_enumerated_tags_and_smart_groups(self):
        research = self.stub('perform_chat_research', returns=[{'DNti': 'External'}])
        skill = self.stub('perform_chat_skill')
        mentions = self.stub('summarize_mentions')
        search = self.stub('show_search')
        workspace = self.stub('load_workspace')
        archive = self.stub('compress_database')
        unscoped = (
            (research, 'chat_research', {'query': 'fixture', 'sources': ['databases']}),
            (skill, 'run_chat_skill', {'name': 'Fixture'}),
            (mentions, 'summarize_highlights', {'kind': 'mentions', 'uuids': ['doc']}),
            (search, 'open_in_ui', {'target': 'search'}),
            (workspace, 'open_in_ui', {'target': 'workspace', 'name': 'Fixture'}),
        )
        db = self.app.db
        for collection, kind, tag in (('tag_groups', 'group', 'group tag'), ('smart_groups', 'smart group', 'no tag')):
            with self.subTest(collection=collection):
                isolated = self.app.record(collection, record_type=kind, tag_type=tag, excluded=True)
                db.parents.remove(isolated)
                getattr(db, collection).append(isolated)
                for command, tool, args in unscoped:
                    self.error('privacy_excluded', tool, **args)
                    command.assert_not_called()
                for self.include_excluded in (False, True):
                    self.error('privacy_excluded', 'maintain_database', op='compress', to='/tmp/archive.zip')
                archive.assert_not_called()
                self.include_excluded = False
                hit, = self.result('chat_research', query='fixture', sources=['web'])['hits']
                self.assertEqual(hit['title'], 'External')
                research.assert_called_once_with('fixture', sources=['web'], maximum_results=10)
                research.reset_mock()
                isolated.exclude_from_chat = False

    def test_workspaces_search_and_record_ui_are_scoped_without_secondary_rules(self):
        self.app.workspaces = ['Fixture']
        self.assertEqual(self.result('list_workspaces'), {'workspaces': ['Fixture']})
        load = self.stub('load_workspace', returns=True)
        search = self.stub('show_search', returns=True)
        self.exclude_db()
        self.error('privacy_excluded', 'open_in_ui', target='workspace', name='Fixture')
        self.error('privacy_excluded', 'open_in_ui', target='search', query='fixture')
        load.assert_not_called()
        search.assert_not_called()
        self.app.databases.pop()
        private = self.app.record('private-group', record_type='group', excluded=True)
        self.error('privacy_excluded', 'open_in_ui', target='workspace', name='Fixture')
        self.error('privacy_excluded', 'open_in_ui', target='search', query='fixture')
        private.exclude_from_chat = False
        self.result('open_in_ui', target='search', query='fixture', comparison='no case', exclude_subgroups=True)
        search.assert_called_once_with('fixture', comparison=EnumValue('noca'), exclude_subgroups=True)
        error = self.error('validation_error', 'open_in_ui', target='search', comparison='invalid')
        self.assertIn('fuzzy, no case, no umlauts, related', error['message'])
        self.assertEqual(search.call_count, 1)
        self.result('open_in_ui', target='workspace', name='Fixture')
        load.assert_called_once_with('Fixture')
        for op in ('save', 'delete'):
            change = self.stub(op + '_workspace', returns=True)
            self.result('manage_workspace', op=op, name='Fixture')
            change.assert_called_once_with('Fixture')
        window = self.stub('open_window', returns=object())
        tab = self.stub('open_tab', returns=object())
        self.result('open_in_ui', target='window', uuid='doc', force=True)
        self.result('open_in_ui', target='tab', uuid='doc')
        window.assert_called_once_with(record=self.doc, force=True)
        tab.assert_called_once_with(record=self.doc)
        self.doc.exclude_from_chat = True
        self.error('privacy_excluded', 'open_in_ui', target='window', uuid='doc')
        self.error('privacy_excluded', 'open_in_ui', target='tab', uuid='doc')
        self.assertEqual(window.call_count, 1)
        self.assertEqual(tab.call_count, 1)
        self.app.terminology = TerminologyProfile('dt3')
        self.error('unsupported_dt3', 'open_in_ui', target='search', query='fixture')
        self.assertEqual(search.call_count, 1)
        self.assertFalse([entry for entry in self.app.log if entry[0] == 'rule'])


if __name__ == '__main__':
    unittest.main()
