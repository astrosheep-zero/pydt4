"""Offline DT4 vocabulary contracts; every event goes to an injected sender."""
import ast
import ctypes as C
from copy import deepcopy
from datetime import datetime, timezone
import gzip
import inspect
import json
from pathlib import Path
import plistlib
import sys
import tempfile
from typing import get_type_hints
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from pydt4 import DEVONthink, Record, ThinkWindow, ThinkTab, UnsupportedFeatureError
from pydt4.aevent import (AEDescriptor, AERecord, EnumValue, factory, fourcc,
                          id_spec, pack, typecode, unpack)
from pydt4.models import Reminder, snake
from pydt4.sdef import (COMMANDS, DT4_COMMAND_METHODS, ENUMERATIONS,
                        EXTENSION_COMMAND_METHODS, TerminologyProfile)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
# Independently transcribed from 4.4.2: event IDs are case-sensitive; ! is required.
# Direct: R required, O optional, - absent. Parameters use dictionary Cocoa keys.
WIRE = {
    'addFrontMatterCmd': ('cdbd', 'R', 'for:DTfo! to:DTto!'),
    'addReminderCmd': ('cdA3', 'R', 'to:DTto!'),
    'addTagsCmd': ('cdb8', 'R', 'to:DTto!'),
    'defineCustomMetadataCmd': ('cdba', 'R', 'type:fltp title:DNti values:MDvl format:MDfm currency:MDcu'),
    'downloadImageForPromptCmd': ('cda3', 'R', 'image:imaA engine:DTeg model:DTmd aspectRatio:ptar quality:DTqa seed:DTse'),
    'displayChatDialogCmd': ('cdf0', 'R', 'title:pnam role:Drol prompt:Dpro! model:DTmd engine:DTeg temperature:DTtm'),
    'displayDateEditorCmd': ('cd9f', 'O', 'defaultDate:dfdt info:info'),
    'existsRecordWithContentHashCmd': ('cd9d', 'R', 'in:DTin'),
    'getChatCapabilitiesForEngineCmd': ('cdb1', 'R', 'model:DTmd!'),
    'getChatModelsForEngineCmd': ('cdb0', 'R', ''),
    'getChatResponseForMessageCmd': ('cda2', 'R', 'record:DTrc mode:DTmu image:imaA url:pURL model:DTmd role:Drol engine:DTeg temperature:DTtm thinking:DTtn toolcalls:DTtl usage:DTug filetype:fltp'),
    'getFeedItemsCmd': ('cdA5', 'R', 'baseURL:DTbU'),
    'getFrontMatterCmd': ('cdbc', '-', 'defaultValue:DTdv for:DTfo! from:DTfr!'),
    'getMetadataOfCmd': ('cda4', 'O', 'baseURL:DTbU markdown:mkdn'),
    'getVersionsCmd': ('cda7', '-', 'record:DTrc!'),
    'importAttachmentsCmd': ('cdA6', '-', 'record:DTrc! to:DTto'),
    'lookupRecordsWithContentHashCmd': ('cd9e', 'R', 'in:DTin'),
    'markCmd': ('mk01', '-', 'record:DTrc! strings:DTms! style:DTma caseInsensitive:DTmi anchored:DTmn firstOccurrence:DTm1 to:DTto destinationPage:DTlp color:DTmc comments:DTco'),
    'performBatchConfigurationCmd': ('cdb2', 'R', 'record:DTrc!'),
    'performChatResearchCmd': ('cdaf', 'R', 'sources:DTrs! maxResults:DTmr!'),
    'performChatSkillCmd': ('cdb7', '-', 'name:pnam! message:DTrq record:DTrc model:DTmd engine:DTeg'),
    'removeTagsCmd': ('cdb9', 'R', 'from:DTfr!'),
    'resolveDOIMetadataCmd': ('cdb3', 'O', 'record:DTrc apply:DTap rename:DTrn contactEmail:DTem'),
    'resolveBookMetadataCmd': ('cdb4', 'O', 'record:DTrc apply:DTap rename:DTrn key:DTky'),
    'downloadPDFFromDOICmd': ('cdb5', 'R', 'to:DTto name:pnam contactEmail:DTem'),
    'searchCrossRefCmd': ('cdb6', 'R', 'maxResults:DTmr contactEmail:DTem'),
    'restoreRecordWithCmd': ('cda8', '-', 'version:vers!'),
    'saveVersionCmd': ('cda6', '-', 'record:DTrc!'),
    'showSearchCmd': ('cdaa', 'O', 'comparison:DTcp excludeSubgroups:DTqx'),
    'summarizeContentsCmd': ('cdA4', '-', 'in:DTin records:DTrs! to:DTto! as:fltp'),
    'summarizeTextCmd': ('cdB0', 'R', 'as:fltp'),
    'transcribeCmd': ('cda5', '-', 'record:DTrc! language:lang timestamps:tist'),
    'updateCmd': ('cda9', '-', 'record:DTrc! text:DTwt! mode:DTmu! url:pURL'),
    'updateFrontMatterCmd': ('cdbb', '-', 'record:DTrc! values:DTwv!'),
}
EVIDENCE = json.loads((ROOT / 'docs/compatibility/dictionaries.json').read_text())['dt4']
ENUMS = {'ChatEngine': 'ChEg', 'ImageEngine': 'ImEg', 'ChatUsage': 'ChUg',
         'SummaryStyle': 'Ssty', 'UpdateMode': 'Umod'}


def client(version='dt4', result=None):
    events = []
    def sender(event, timeout):
        events.append(event)
        reply = factory('appleEventWithEventClass:eventID:targetDescriptor:returnID:transactionID:',
            fourcc('aevt'), fourcc('ansr'), factory('nullDescriptor').ptr, -1, 0,
            argtypes=(C.c_uint32, C.c_uint32, C.c_void_p, C.c_int16, C.c_int32))
        if result is not None:
            reply.put_param('----', pack(result))
        return reply
    return DEVONthink(terminology=version, sender=sender), events


def parameter_name(name):
    return 'as_' if name == 'as' else 'in_' if name == 'in' else snake(name)


def example(types):
    # Native descriptors and deliberately falsy values exercise presence, not truthiness.
    for typ, value in [('record', id_spec('DTrc', 7)), ('content', id_spec('DTcn', 8)),
            ('parent', id_spec('DTpr', 9)), ('database', id_spec('DTkb', 1)),
            ('specifier', id_spec('thtb', 2)), ('dictionary', {}), ('boolean', False),
            ('integer', 0), ('real', 0.0), ('date', datetime(2026, 11, 1, 8, tzinfo=timezone.utc)),
            ('raw data', b'\x00\xff'), ('chat engine', EnumValue('CGPT')),
            ('image engine', EnumValue('FlxP')), ('chat usage', EnumValue('UgU0')),
            ('summary style', EnumValue('SfLi')), ('summary type', EnumValue('mkdn')),
            ('update mode', EnumValue('UmAp')), ('search comparison', EnumValue('noca'))]:
        if typ in types:
            return value
    if any(t.endswith('[]') for t in types):
        return []
    return ''


def arguments(key):
    command = EVIDENCE['commands']['DTpa' + WIRE[key][0]]
    direct = example(command['direct']['types']) if command['direct'] else None
    kwargs = {parameter_name(name): example(value['types']) for name, value in command['parameters'].items()}
    return direct, kwargs


class DT4VocabularyTests(unittest.TestCase):
    def test_complete_manifest_and_stable_dt3_templates(self):
        old, new = TerminologyProfile('dt3'), TerminologyProfile('dt4')
        self.assertEqual(len(COMMANDS), 93)
        self.assertEqual(len(ENUMERATIONS), 12)
        self.assertEqual(len(old.commands), 116)
        self.assertEqual(len(new.commands), 150)
        self.assertEqual(len(old.enumerations), 19)
        self.assertEqual(len(new.enumerations), 24)
        self.assertEqual(len(old.record_types), 12)
        self.assertEqual(len(new.record_types), 12)
        self.assertEqual(set(old.record_types), set(new.record_types))
        self.assertEqual(set(new.commands) - set(old.commands), set(WIRE))
        self.assertEqual(set(old.commands) - set(COMMANDS), set(EXTENSION_COMMAND_METHODS.values()))
        self.assertEqual(set(DT4_COMMAND_METHODS.values()), set(WIRE))
        self.assertEqual(len(DT4_COMMAND_METHODS), 34)
        self.assertEqual(DT4_COMMAND_METHODS['get_metadata_of'], 'getMetadataOfCmd')
        self.assertEqual(new.commands['getMetadataCmd']['AppleEventCode'], 'cd9c')
        self.assertTrue(callable(DEVONthink.get_metadata))
        self.assertNotIn('get_metadata', DT4_COMMAND_METHODS)  # Existing custom metadata keeps its API.
        self.assertEqual({v['AppleEventClassCode'] + v['AppleEventCode'] for v in new.commands.values()},
                         set(EVIDENCE['commands']))

    def test_144_distinct_source_defined_typed_command_methods(self):
        from test_pydt4 import method_name  # Reuse the historical 93 public names.
        names = ({method_name(key): key for key in COMMANDS}
                 | EXTENSION_COMMAND_METHODS | DT4_COMMAND_METHODS)
        self.assertEqual(len(names), 150)
        self.assertEqual(set(names.values()), set(TerminologyProfile('dt4').commands))
        tree = ast.parse(inspect.getsource(DEVONthink))
        methods = {node.name: node for node in tree.body[0].body if isinstance(node, ast.FunctionDef)}
        for name, key in names.items():
            with self.subTest(method=name, command=key):
                self.assertIn(name, methods)
                method = DEVONthink.__dict__[name]
                self.assertTrue(inspect.isfunction(method))
                self.assertEqual(set(get_type_hints(method)),
                                 set(inspect.signature(method).parameters) - {'self'} | {'return'})
                calls = [node for node in ast.walk(methods[name]) if isinstance(node, ast.Call)
                         and isinstance(node.func, ast.Attribute) and node.func.attr in ('_command', '_find')]
                self.assertEqual(len(calls), 1)
                self.assertIsInstance(calls[0].args[0], ast.Constant)
                self.assertIn(calls[0].args[0].value, (key, key[:-3]))

    def test_all_28_wire_contracts_and_alias_keys(self):
        app, events = client()
        for key, (event_id, presence, params) in WIRE.items():
            with self.subTest(command=key):
                info = app.terminology.commands[key]
                expected = {name: code.rstrip('!') for token in params.split() for name, code in [token.split(':')]}
                self.assertEqual(info['Arguments'], {name: {'AppleEventCode': code} for name, code in expected.items()})
                self.assertEqual(set(app.terminology.required_arguments.get(key, [])),
                                 {token.split(':')[0] for token in params.split() if token.endswith('!')})
                shape = app.terminology.direct_arguments[key]
                self.assertEqual(shape is None, presence == '-')
                if shape is not None:
                    self.assertEqual(shape['optional'], presence == 'O')
                direct, kwargs = arguments(key)
                for spelling in (key, key[:-3]):
                    before = len(events)
                    self.assertIsNone(app.call_command(spelling, direct, **kwargs))
                    self.assertEqual(len(events), before + 1)
                    event = events[-1]
                    self.assertEqual(unpack(event.attribute('evcl')), EnumValue('DTpa'))
                    self.assertEqual(unpack(event.attribute('evid')), EnumValue(event_id))
                    self.assertEqual(event.count, len(expected) + (presence != '-'))
                    if presence != '-':
                        self.assertEqual((event.param('----').type, event.param('----').data), (pack(direct).type, pack(direct).data))
                    for name, code in expected.items():
                        self.assertEqual((event.param(code).type, event.param(code).data),
                                         (pack(kwargs[parameter_name(name)]).type, pack(kwargs[parameter_name(name)]).data))

    def test_required_and_unknown_arguments_refuse_before_send(self):
        app, events = client()
        old, old_events = client('dt3')
        for key, (_, presence, _) in WIRE.items():
            with self.subTest(command=key):
                direct, kwargs = arguments(key)
                if presence == 'R':
                    with self.assertRaisesRegex(TypeError, 'requires a direct argument'):
                        app.call_command(key, **kwargs)
                elif presence == '-':
                    with self.assertRaisesRegex(UnsupportedFeatureError, 'no direct'):
                        app.call_command(key, 'unexpected', **kwargs)
                for required in app.terminology.required_arguments.get(key, []):
                    name = parameter_name(required)
                    for missing in ({k: v for k, v in kwargs.items() if k != name}, {**kwargs, name: None}):
                        with self.assertRaisesRegex(TypeError, 'requires argument'):
                            app.call_command(key, direct, **missing)
                with self.assertRaisesRegex(TypeError, 'Unexpected argument'):
                    app.call_command(key, direct, **kwargs, unknown_parameter=True)
                with self.assertRaises(UnsupportedFeatureError):
                    old.call_command(key, direct, **kwargs)
        self.assertEqual(events, [])
        self.assertEqual(old_events, [])

    def test_optional_arguments_are_omitted_without_dropping_required_falsy_values(self):
        app, events = client()
        for key, (_, presence, _) in WIRE.items():
            direct, all_args = arguments(key)
            required = {parameter_name(name) for name in app.terminology.required_arguments.get(key, [])}
            kwargs = {name: value if name in required else None for name, value in all_args.items()}
            app.call_command(key, None if presence == 'O' else direct, **kwargs)
            self.assertEqual(events[-1].count, len(required) + (presence == 'R'))
        app.call_command('getChatResponseForMessageCmd', [], thinking=False, temperature=0, toolcalls=False)
        self.assertEqual(unpack(events[-1].param('----')), [])
        for code, value in [('DTtn', False), ('DTtm', 0), ('DTtl', False)]:
            self.assertEqual(unpack(events[-1].param(code)), value)

    def test_chat_target_and_explicit_missing_prompt(self):
        app, events = client()
        for cls, code in [(ThinkWindow, 'thwi'), (ThinkTab, 'thtb')]:
            target = cls(app._bridge, id_spec(code, 5))
            for direct in (target, target._spec):
                app.call_command('displayChatDialogCmd', direct, prompt=EnumValue('msng'))
                self.assertEqual(events[-1].param('----').data, target._spec.data)
                self.assertEqual(unpack(events[-1].param('Dpro')), EnumValue('msng'))
                app.call_command('displayChatDialogCmd', direct, prompt=typecode('msng'))
                self.assertEqual(events[-1].param('Dpro').type, fourcc('type'))
        for invalid in (False, 0, 'tab', ThinkTab(None, None)):
            with self.assertRaisesRegex(TypeError, 'object specifier'):
                app.call_command('displayChatDialogCmd', invalid, prompt='')

    def test_new_enums_names_codes_synonyms_and_isolation(self):
        app, events = client()
        old, old_events = client('dt3')
        self.assertEqual(set(app.terminology.enumerations) - set(TerminologyProfile('dt3').enumerations), set(ENUMS))
        for name, code in ENUMS.items():
            with self.subTest(domain=name):
                self.assertEqual(app.terminology.enumerations[name]['AppleEventCode'], code)
                for value in EVIDENCE['enums'][code]['values'].values():
                    for alias in [value['name'], value['code'], EnumValue(value['code'])] + [s['name'] for s in value.get('synonyms', [])]:
                        self.assertEqual(app.terminology.resolve_enum(name, alias), EnumValue(value['code']))
                with self.assertRaises(ValueError):
                    app.terminology.resolve_enum(name, EnumValue('xxxx'))
                with self.assertRaisesRegex(UnsupportedFeatureError, 'dt3: enum domain'):
                    old.terminology.resolve_enum(name, 'anything')
        self.assertEqual(events, [])
        self.assertEqual(old_events, [])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'local.scriptSuite'
            path.write_bytes(plistlib.dumps({'Enumerations': {'ChatEngine': {'Enumerators': {'Local': 'locl'}}},
                'Commands': {'getMetadataOfCmd': {'AppleEventCode': 'test'}}}))
            extended = app.terminology.with_script_suite(path)
            other = DEVONthink(terminology=extended, sender=app._bridge.sender)
            extended.commands['getMetadataOfCmd']['AppleEventCode'] = 'gone'
            self.assertEqual(other.terminology.commands['getMetadataOfCmd']['AppleEventCode'], 'test')
            self.assertEqual(app.terminology.commands['getMetadataOfCmd']['AppleEventCode'], 'cda4')
            self.assertEqual(other.terminology.resolve_enum('ChatEngine', 'Local'), EnumValue('locl'))
            with self.assertRaises(ValueError):
                app.terminology.resolve_enum('ChatEngine', 'Local')
            self.assertNotIn('ChatEngine', TerminologyProfile('dt3').enumerations)

    def test_nullable_results_are_local_to_declared_new_contracts(self):
        for key in WIRE:
            direct, kwargs = arguments(key)
            nullable = 'missing value' in EVIDENCE['commands']['DTpa' + WIRE[key][0]]['result']['types']
            for missing in (EnumValue('msng'), typecode('msng')):
                app, _ = client(result=missing)
                self.assertEqual(app.call_command(key, direct, **kwargs), None if nullable else EnumValue('msng'))
        for version in ('dt3', 'dt4'):
            app, _ = client(version, result=EnumValue('msng'))
            self.assertEqual(app.get_metadata(for_='key', from_=Record(app._bridge, id_spec('DTrc', 1))), EnumValue('msng'))
        # Both add_front_matter and update_front_matter must pack None as AppleScript missing value (type 'msng').
        app, events = client('dt4', result=True)
        rec = Record(app._bridge, id_spec('DTrc', 1))
        app.add_front_matter(None, for_='draft', to=rec)
        direct_desc = events[-1].param('----')
        self.assertEqual((direct_desc.type, unpack(direct_desc)), (fourcc('type'), EnumValue('msng')))
        app.update_front_matter(record=rec, values={'status': 'done', 'draft': None})
        usrf = events[-1].param('DTwv').param('usrf')
        pairs = {unpack(usrf.item(i)): usrf.item(i + 1) for i in range(1, usrf.count, 2)}
        self.assertEqual((pairs['draft'].type, unpack(pairs['draft'])), (fourcc('type'), EnumValue('msng')))

    def test_binary_results_only_decode_declared_raw_data_and_preserve_other_descriptors(self):
        for key in ('downloadImageForPromptCmd', 'getChatResponseForMessageCmd'):
            for data in (b'', b'\x00\xffbinary\x80'):
                for typ in ('****', 'tdta', 'rdat'):
                    app, _ = client(result=AEDescriptor.raw(typ, data))
                    self.assertEqual(app.call_command(key, 'offline fixture'), data)
            for typ in ('JPEG', 'zzzz'):
                app, _ = client(result=AEDescriptor.raw(typ, b'opaque'))
                result = app.call_command(key, 'offline fixture')
                self.assertIsInstance(result, AEDescriptor)
                self.assertEqual((result.type, result.data), (fourcc(typ), b'opaque'))
        for version in ('dt3', 'dt4'):
            app, _ = client(version, result=AEDescriptor.raw('****', b'legacy'))
            self.assertEqual(app.download('offline fixture'), b'legacy')
            self.assertIsInstance(app.call_command('downloadCmd', 'offline fixture'), AEDescriptor)
        app, _ = client(result=AEDescriptor.raw('****', b'not declared binary'))
        self.assertIsInstance(app.call_command('getMetadataOfCmd'), AEDescriptor)

    def test_nested_dynamic_results_keep_objects_dates_and_fourcc_fields(self):
        date = datetime(2026, 11, 1, 8, tzinfo=timezone.utc)
        fixtures = {
            'getChatCapabilitiesForEngineCmd': AERecord(CHcw=0, CHds=False, DTtn=True, DTtl=False, CHvi=True),
            'performChatResearchCmd': [AERecord(DNti='Title', DNtc='Text', CHas='Abstract', CHat='Author', pURL='offline')],
            'resolveDOIMetadataCmd': AERecord(Ddoi='10/offline', CHat=['A', 'B'], DTyr='2026'),
            'resolveBookMetadataCmd': AERecord(DNti='Book', isbn='123', DTpc=0),
            'getFeedItemsCmd': [AERecord(DNti='Item', tags=[], DNec=[{'length': 0, 'url': 'offline'}])],
            'getChatResponseForMessageCmd': {'nested': [id_spec('DTrc', 7), {'date': date, 'empty': [], 'missing': None}]},
            'getMetadataOfCmd': {'title': 'Metadata', 'tags': []},
            'getVersionsCmd': [id_spec('DTrc', 8)],
            'saveVersionCmd': id_spec('DTrc', 9),
            'importAttachmentsCmd': [id_spec('DTcn', 10)],
            'lookupRecordsWithContentHashCmd': [id_spec('DTrc', 11)],
            'downloadPDFFromDOICmd': id_spec('DTcn', 12),
            'addReminderCmd': id_spec('DTrm', 13),
            'displayDateEditorCmd': date,
        }
        for key, value in fixtures.items():
            with self.subTest(command=key):
                app, events = client(result=value)
                direct, kwargs = arguments(key)
                result = app.call_command(key, direct, **kwargs)
                if key == 'getChatResponseForMessageCmd':
                    self.assertIsInstance(result['nested'][0], Record)
                    self.assertIs(result['nested'][0]._bridge, app._bridge)
                    self.assertEqual(result['nested'][1], {'date': date, 'empty': [], 'missing': None})
                elif key == 'addReminderCmd':
                    self.assertIsInstance(result, Reminder)
                    self.assertIs(result._bridge, app._bridge)
                elif isinstance(value, AEDescriptor) or (isinstance(value, list) and isinstance(value[0], AEDescriptor)):
                    record = result[0] if isinstance(result, list) else result
                    self.assertIsInstance(record, Record)
                    self.assertIs(record._bridge, app._bridge)
                else:
                    self.assertEqual(result, value)
                self.assertEqual(len(events), 1)

    def test_native_typed_record_results_in_scalars_lists_and_nested_containers(self):
        date = datetime(2026, 11, 1, 8, tzinfo=timezone.utc)
        cases = [
            ('defineCustomMetadataCmd', 'MDdf', AERecord(MDid='stage', DNti='Stage', MDvl=['A', 'B']), False),
            ('getChatCapabilitiesForEngineCmd', 'CHmc', AERecord(CHcw=0, CHds=False, CHvi=True), False),
            ('resolveBookMetadataCmd', 'DTbm', AERecord(DNti='Book', CHat=['A'], DTpc=0), False),
            ('resolveDOIMetadataCmd', 'DTdo', AERecord(Ddoi='10/offline', CHat=['A', 'B']), False),
            ('searchCrossRefCmd', 'DTdo', AERecord(Ddoi='10/offline', CHat=['A', 'B']), True),
            ('performChatResearchCmd', 'CHrr', AERecord(DNti='Title', CHat='Author', pURL='offline'), True),
            ('getFeedItemsCmd', 'DNfi', AERecord(DNti='Item', tags=[], DNec=[{'date': date, 'missing': None}]), True),
        ]
        for key, code, fields, is_list in cases:
            with self.subTest(command=key):
                typed = pack(fields).coerce(code)
                self.assertEqual(typed.type, fourcc(code))
                app, _ = client(result=[typed, typed] if is_list else typed)
                direct, kwargs = arguments(key)
                self.assertEqual(app.call_command(key, direct, **kwargs), [fields, fields] if is_list else fields)
        nested = pack(AERecord(DNti='nested')).coerce('DNfi')
        typed = pack(AERecord(DNti='outer', DNec=[{'item': nested, 'record': id_spec('DTrc', 6),
                                                'date': date, 'missing': None}])).coerce('DNfi')
        app, _ = client(result=[typed])
        result = app.call_command('getFeedItemsCmd', '')[0]['DNec'][0]
        self.assertEqual(result['item'], {'DNti': 'nested'})
        self.assertIsInstance(result['record'], Record)
        self.assertIs(result['record']._bridge, app._bridge)
        self.assertEqual(result['date'], date)
        self.assertIsNone(result['missing'])
        for key, descriptor in [('getFeedItemsCmd', pack(AERecord(DNti='opaque')).coerce('DTdo')),
                                ('getChatResponseForMessageCmd', typed), ('getTitleCmd', typed)]:
            app, _ = client(result=descriptor)
            self.assertIsInstance(app.call_command(key, ''), AEDescriptor)

    def test_installed_dictionary_independently_matches_new_contracts(self):
        path = Path('/Applications/DEVONthink.app/Contents/Resources/DEVONthink.sdef')
        if not path.exists():
            self.skipTest('Installed dictionary unavailable; frozen wire contracts still run')
        root = ET.parse(path).getroot()
        app, _ = client()
        for key, (event, _, _) in WIRE.items():
            node = next(n for n in root.findall('.//command') if n.get('code') == 'DTpa' + event)
            frozen = EVIDENCE['commands']['DTpa' + event]
            self.assertEqual(frozen['description'], node.get('description'))
            for actual, expected in [(node.find('direct-parameter'), frozen['direct']), (node.find('result'), frozen['result'])]:
                if actual is None:
                    self.assertIsNone(expected)
                    continue
                types = ([actual.get('type')] if actual.get('type') else []) + [
                    n.get('type') + ('[]' if n.get('list') == 'yes' else '') for n in actual.findall('type')]
                self.assertEqual(expected['types'], types)
                self.assertEqual(expected['optional'], actual.get('optional') == 'yes')
                if actual.tag == 'direct-parameter':
                    self.assertEqual(app.terminology.direct_arguments[key], {
                        'optional': actual.get('optional') == 'yes',
                        'types': sorted(t for t in types if t != 'missing value' or actual.get('optional') != 'yes')})
                else:
                    self.assertEqual(app.terminology.result_types[key], types)
            params = {p.find('cocoa').get('key'): p for p in node.findall('parameter')}
            self.assertEqual(set(params), set(frozen['parameters']))
            for name, p in params.items():
                self.assertEqual(app.terminology.commands[key]['Arguments'][name]['AppleEventCode'], p.get('code'))
                self.assertEqual(name in app.terminology.required_arguments.get(key, []), p.get('optional') != 'yes')
        for name, code in ENUMS.items():
            node = next(n for n in root.findall('.//enumeration') if n.get('code') == code)
            for enumerator in node.findall('enumerator'):
                for label in [enumerator.get('name')] + [s.get('name') for s in enumerator.findall('synonym')]:
                    self.assertEqual(app.terminology.resolve_enum(name, label), EnumValue(enumerator.get('code')))
        for name, frozen in EVIDENCE['record_types'].items():
            node = next(n for n in root.findall('.//record-type') if n.get('name') == name)
            self.assertEqual(frozen['code'], node.get('code'))
            self.assertEqual({p['code'] for p in frozen['properties'].values()}, {p.get('code') for p in node.findall('property')})

    def test_historical_core_proofs_pin_actual_sources_without_relaxing_fresh_runs(self):
        from check_live_matrix import validate
        for target in ('dt3', 'dt4'):
            path = ROOT / 'docs/compatibility' / target
            data = json.loads((path / 'results.json').read_text())
            report = (path / 'REPORT.md').read_text()
            self.assertEqual(validate(data, report)['commands'], 10)
            altered = deepcopy(data)
            altered['metadata']['source_sha256']['pydt4/models.py'] = 'forged'
            with self.assertRaisesRegex(ValueError, 'source revisions'):
                validate(altered, report)
            altered = deepcopy(data)
            altered['metadata']['run_id'] = 'new-run-must-match-current-source'
            live_model = ROOT / 'pydt4/models.py'
            with patch.object(Path, 'read_bytes', autospec=True, side_effect=lambda p: original_read(p) + b'\n# tampered\n' if p == live_model else original_read(p)):
                with self.assertRaisesRegex(ValueError, 'source revisions'):
                    validate(altered, report)
            archive_name = 'core-source-2715e36.json.gz' if target == 'dt3' else 'core-source-02ca533.json.gz'
            archive = ROOT / 'docs/compatibility' / archive_name
            sources = json.loads(gzip.decompress(archive.read_bytes()))
            sources['pydt4/models.py'] += '\n# tampered\n'
            with patch.object(Path, 'read_bytes', autospec=True, side_effect=lambda p: gzip.compress(json.dumps(sources).encode()) if p == archive else original_read(p)):
                with self.assertRaisesRegex(ValueError, 'source revisions'):
                    validate(data, report)


original_read = Path.read_bytes
