"""Focused DT3/DT4 wire contracts. Injected senders never launch applications."""
import ctypes as C
from copy import deepcopy
import inspect
import json
from pathlib import Path
import plistlib
import sys
import tempfile
import unittest
from unittest.mock import patch

from pydt4 import (DEVONthink, Record, SmartGroup, ThinkWindow, ThinkTab,
                   UnsupportedFeatureError, load_script_suite)
from pydt4.aevent import EnumValue, factory, fourcc, id_spec, all_spec, pack, unpack
from pydt4.sdef import COMMANDS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from check_terminology import codes, differences, inherited


def client(version):
    events = []
    def sender(event, timeout):
        events.append(event)
        reply = factory('appleEventWithEventClass:eventID:targetDescriptor:returnID:transactionID:',
            fourcc('aevt'), fourcc('ansr'), factory('nullDescriptor').ptr, -1, 0,
            argtypes=(C.c_uint32, C.c_uint32, C.c_void_p, C.c_int16, C.c_int32))
        event_id = unpack(event.attribute('evid')).code
        if event_id == 'cd08':
            reply.put_param('----', id_spec('DTrc', 12))
        elif event_id == 'getd':
            reply.put_param('----', id_spec('DTrc', 1))
        elif event_id == 'cnte':
            reply.put_param('----', pack(2))
        return reply
    return DEVONthink(terminology=version, sender=sender), events


class CompatibilityTests(unittest.TestCase):
    def test_target_selection_does_not_contact_an_application(self):
        with patch('pydt4.sdef.Path.exists', return_value=True):
            self.assertEqual(DEVONthink().terminology.name, 'dt4')
        with patch('pydt4.sdef.Path.exists', return_value=False):
            self.assertEqual(DEVONthink().terminology.name, 'dt3')
        with patch('pydt4.sdef.Path.exists', side_effect=AssertionError('unnecessary discovery')):
            self.assertEqual(DEVONthink(terminology='dt3')._bridge.bundle_id, 'com.devon-technologies.think3')
            self.assertEqual(DEVONthink('com.devon-technologies.think').terminology.name, 'dt4')
            self.assertEqual(DEVONthink('example.custom', terminology='dt4').terminology.name, 'dt4')
        with self.assertRaisesRegex(ValueError, 'explicit terminology'):
            DEVONthink('example.custom')
        with self.assertRaisesRegex(ValueError, 'different DEVONthink versions'):
            DEVONthink('com.devon-technologies.think3', terminology='dt4')

    def test_mixed_clients_and_returned_objects_keep_their_bridge(self):
        a, a_events = client('dt3')
        b, b_events = client('dt4')
        old = a.create_record_with({'name': 'three', 'type': 'script'})
        new = b.create_record_with({'name': 'four', 'type': 'script'})
        self.assertEqual(unpack(a_events[-1].param('----').keyword('DTty')), EnumValue('scpt'))
        self.assertEqual(unpack(b_events[-1].param('----').keyword('DTty')), EnumValue('apsc'))
        for app, record, events in [(a, old, a_events), (b, new, b_events)]:
            self.assertIsInstance(record, Record)
            self.assertIs(record._bridge, app._bridge)
            record.name = 'updated'
            self.assertEqual(unpack(events[-1].param('data')), 'updated')
            record.duplicate(record)
            self.assertEqual(unpack(events[-1].attribute('evid')), EnumValue('clon'))
            self.assertIs(record._bridge.terminology, app.terminology)
            self.assertEqual(events[-1].attribute('addr').data.decode('utf-8'), app._bridge.bundle_id)
        self.assertIsNot(a.terminology.commands, b.terminology.commands)

    def test_removed_arguments_are_optional_but_never_silently_ignored(self):
        a, ae = client('dt3')
        b, be = client('dt4')
        for name in ('import_path', 'index_path'):
            getattr(a, name)('/tmp/fixture', type='txt')
            self.assertEqual(unpack(ae[-1].param('DTty')), EnumValue('txt '))
            getattr(b, name)('/tmp/fixture')
            self.assertIsNone(be[-1].param('DTty'))
            before = len(be)
            with self.assertRaisesRegex(UnsupportedFeatureError, "argument 'type'"):
                getattr(b, name)('/tmp/fixture', type='txt')
            self.assertEqual(len(be), before)
        with self.assertRaisesRegex(UnsupportedFeatureError, 'command'):
            b.call_command('notInThisProfile')

    def test_collection_count_has_an_explicit_scoped_direct_selection(self):
        for version in ('dt3', 'dt4'):
            app, events = client(version)
            database = app.databases[0]
            with self.assertWarns(DeprecationWarning):
                records = database.records
            filtered = records.whose(Record.name == 'needle')
            for collection, expected in [(app.databases, all_spec('DTkb')),
                    (records, all_spec('DTrc', database._spec)),
                    (filtered, filtered._selection),
                    (database.smart_groups, all_spec('DTsg' if version == 'dt3' else 'DTsx', database._spec))]:
                with self.subTest(version=version, selection=collection._want):
                    before = len(events)
                    self.assertEqual(len(collection), 2)
                    self.assertEqual(len(events), before + 1)
                    event = events[-1]
                    self.assertEqual(unpack(event.attribute('evcl')), EnumValue('core'))
                    self.assertEqual(unpack(event.attribute('evid')), EnumValue('cnte'))
                    self.assertEqual(event.param('----').type, fourcc('obj '))
                    self.assertEqual(event.param('----').data, expected.data)
                    self.assertEqual(event.count, 1)
            # Explicit container/class callers retain their separate count form.
            self.assertEqual(app._bridge.count(database._spec, 'DTrc'), 2)
            self.assertEqual(events[-1].param('----').data, database._spec.data)
            self.assertEqual(unpack(events[-1].param('kocl')), EnumValue('DTrc'))
            self.assertEqual(events[-1].count, 2)

    def test_sheet_commands_encode_dt4_direct_targets_and_keep_dt3_context(self):
        cases = [('get_cell', 'getCellCmd', 'cd61', {'column': 'Title', 'row': 1}, {'DTcx': 'Title', 'DTrx': 1}),
                 ('set_cell', 'setCellCmd', 'cd62', {'column': 2, 'row': 1, 'to': 'value'}, {'DTcx': 2, 'DTrx': 1, 'DTto': 'value'}),
                 ('add_row', 'addRowCmd', 'cd63', {'cells': ['value']}, {'DTce': ['value']}),
                 ('delete_row', 'deleteRowCmd', 'cd64', {'position': 1}, {'kpos': 1})]
        old, old_events = client('dt3')
        app, events = client('dt4')
        for method, key, event_id, kwargs, params in cases:
            getattr(old, method)(**kwargs)
            self.assertIsNone(old_events[-1].param('----'))
            for cls, code in [(Record, 'DTrc'), (ThinkWindow, 'thwi'), (ThinkTab, 'thtb')]:
                with self.subTest(command=key, target=cls.__name__):
                    target = cls(app._bridge, id_spec(code, 7))
                    getattr(app, method)(target=target, **kwargs)
                    event = events[-1]
                    self.assertEqual(unpack(event.attribute('evcl')), EnumValue('DTpa'))
                    self.assertEqual(unpack(event.attribute('evid')), EnumValue(event_id))
                    self.assertEqual(event.param('----').type, fourcc('obj '))
                    self.assertEqual(event.param('----').data, target._spec.data)
                    self.assertEqual(event.count, len(params) + 1)
                    for param, value in params.items():
                        self.assertEqual(unpack(event.param(param)), value)
                    app.call_command(key, target._spec, **kwargs)
                    self.assertEqual(events[-1].param('----').data, target._spec.data)
        old.add_row()  # cells remains optional on DT3.
        self.assertIsNone(old_events[-1].param('DTce'))

    def test_sheet_target_omission_and_unsupported_arguments_send_nothing(self):
        app, events = client('dt4')
        old, old_events = client('dt3')
        target = app.databases[0].contents[0]
        for method, key, kwargs in [('get_cell', 'getCellCmd', {'column': 1, 'row': 1}),
                                   ('set_cell', 'setCellCmd', {'column': 1, 'row': 1, 'to': 'value'}),
                                   ('add_row', 'addRowCmd', {'cells': []}),
                                   ('delete_row', 'deleteRowCmd', {'position': 1})]:
            for missing in ({}, {'target': None}):
                with self.subTest(command=key, missing=missing), self.assertRaisesRegex(TypeError, 'requires a direct argument'):
                    getattr(app, method)(**kwargs, **missing)
            with self.assertRaisesRegex(TypeError, 'requires a direct argument'):
                app.call_command(key, **kwargs)
            for invalid in ('current sheet', 1, app.databases[0], Record(None, None)):
                with self.assertRaisesRegex(TypeError, 'requires an object specifier'):
                    getattr(app, method)(target=invalid, **kwargs)
            with self.assertRaisesRegex(UnsupportedFeatureError, 'no direct target'):
                getattr(old, method)(target=target, **kwargs)
            with self.assertRaisesRegex(UnsupportedFeatureError, 'no direct target'):
                old.call_command(key, target._spec, **kwargs)
        with self.assertRaisesRegex(TypeError, "requires argument 'cells'"):
            app.add_row(target=target)
        self.assertEqual(events, [])
        self.assertEqual(old_events, [])
        app.add_row(target=target, cells=[])
        self.assertEqual(unpack(events[-1].param('DTce')), [])

    def test_direct_argument_delta_tracks_presence_optionality_and_types(self):
        normalized = json.loads((ROOT / 'docs/compatibility/dictionaries.json').read_text())
        from pydt4._terminology_data import DEFINITIONS
        for key in ('getCellCmd', 'setCellCmd', 'addRowCmd', 'deleteRowCmd'):
            self.assertIsNone(DEFINITIONS['direct_arguments'][key])
            self.assertEqual(DEFINITIONS['dt4']['direct_arguments'][key], {'optional': False, 'types': ['specifier']})
        self.assertEqual({key: value for key, value in DEFINITIONS['dt4']['required_arguments'].items()
                          if key in COMMANDS}, {'addRowCmd': ['cells']})
        for replacement, expected in [(None, None),
                ({'optional': True, 'types': ['specifier']}, {'optional': True, 'types': ['specifier']}),
                ({'optional': False, 'types': ['text']}, {'optional': False, 'types': ['text']})]:
            changed = deepcopy(normalized['dt4'])
            changed['commands']['DTpacd61']['direct'] = replacement
            delta = differences(normalized['dt3'], changed)['direct_arguments']
            if replacement is None:
                self.assertNotIn('getCellCmd', delta)
            else:
                self.assertEqual(delta['getCellCmd'], expected)
            self.assertNotEqual(delta, DEFINITIONS['dt4']['direct_arguments'])

    def test_synonym_arguments_and_properties_are_still_encoded(self):
        app, events = client('dt4')
        record = app.databases[0].contents[0]
        app.open_window(record=record, force=True)
        self.assertEqual(unpack(events[-1].param('DTfc')), True)
        app.get_links('<a href="x">x</a>', type='html')
        self.assertEqual(unpack(events[-1].param('DTty')), 'html')
        for prop, code in [('date', 'DTda'), ('rich_text', 'DTri'), ('record_type', 'DTty'), ('text_storage', 'ctxt')]:
            getattr(record, prop)
            self.assertEqual(unpack(events[-1].param('----').coerce('reco').keyword('seld')), EnumValue(code))
        # 'subs' remains a selected-text PROPERTY, not a declared DT4 class.
        ThinkWindow(app._bridge, id_spec('thwi', 1)).selected_text
        self.assertEqual(unpack(events[-1].param('----').coerce('reco').keyword('seld')), EnumValue('subs'))

    def test_unsupported_properties_fail_for_read_write_projection_and_filter(self):
        a, ae = client('dt3')
        b, be = client('dt4')
        old = a.databases[0].contents[0]
        old.state_visibility = True
        self.assertEqual(unpack(ae[-1].param('data')), True)
        record, database = b.databases[0].contents[0], b.databases[0]
        operations = [lambda: record.state_visibility, lambda: setattr(record, 'state_visible', True),
            lambda: database.sync_group, lambda: database.contents['state_visibility'],
            lambda: database.contents.whose(Record.state_visibility == True),
            lambda: b.create_record_with({'state_visibility': True}, in_=database)]
        for operation in operations:
            before = len(be)
            with self.assertRaises(UnsupportedFeatureError): operation()
            self.assertEqual(len(be), before)

    def test_smart_group_class_is_not_its_data_type_enum(self):
        for version, code in [('dt3', 'DTsg'), ('dt4', 'DTsx')]:
            app, _ = client(version)
            groups = app.databases[0].smart_groups
            self.assertEqual(groups._want, code)
            self.assertIsInstance(groups[0], SmartGroup)
            self.assertEqual(unpack(groups[0]._spec.coerce('reco').keyword('want')), EnumValue(code))
            self.assertEqual(app.terminology.resolve_enum('DataType', 'smart group'), EnumValue('DTsg'))
        from pydt4.models import object_for_spec
        self.assertIsInstance(object_for_spec(app._bridge, id_spec('DTsx', 1)), SmartGroup)

    def test_enum_filters_bind_to_the_collection_not_global_tables(self):
        a, _ = client('dt3')
        b, events = client('dt4')
        predicate = (Record.type == 'script') & ~(Record.name == 'ignore')
        for app, code in [(a, 'scpt'), (b, 'apsc'), (a, 'scpt')]:
            selection = app.databases[0].contents.whose(predicate)._selection.coerce('reco')
            term = selection.keyword('seld').coerce('reco').keyword('term').item(1).coerce('reco')
            self.assertEqual(unpack(term.keyword('obj2')), EnumValue(code))
        b.search('needle', comparison='related', exclude_subgroups=True)
        self.assertEqual(unpack(events[-1].param('DTcp')), EnumValue('simi'))
        self.assertEqual(unpack(events[-1].param('DTqx')), True)
        with self.assertRaises(ValueError): a.search('needle', in_=a.databases[0], comparison='related')
        with self.assertRaises(ValueError): a.create_record_with({'type': 'email'})
        b.create_record_with({'type': 'email'})
        self.assertEqual(unpack(events[-1].param('----').keyword('DTty')), EnumValue('eml '))
        self.assertEqual(b.terminology.resolve_enum('DataType', EnumValue('scpt')), EnumValue('apsc'))
        self.assertEqual(b.terminology.resolve_enum('DataType', 'AppleScript file'), EnumValue('apsc'))
        self.assertEqual(b.terminology.resolve_enum('DataType', 'multimedia'), EnumValue('quti'))
        b.convert(b.databases[0].contents[0], to='bookmark')
        self.assertEqual(unpack(events[-1].param('DTto')), EnumValue('DTnx'))
        with self.assertRaises(ValueError): a.convert(a.databases[0].contents[0], to='bookmark')

    def test_extension_template_and_per_client_copy_boundaries(self):
        a, ae = client('dt3')
        b, be = client('dt4')
        suite = {'Commands': {'isolatedCmd': {'AppleEventClassCode': 'TEST', 'AppleEventCode': 'only'}}}
        try:
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'extension.scriptSuite'
                path.write_bytes(plistlib.dumps(suite))
                local = b.terminology.with_script_suite(path)
                extended = DEVONthink(terminology=local, sender=b._bridge.sender)
                extended.call_command('isolated')
                self.assertEqual(unpack(be[-1].attribute('evid')), EnumValue('only'))
                self.assertNotIn('isolatedCmd', b.terminology.commands)
                load_script_suite(path)
                for old in (a, b):
                    with self.assertRaises(UnsupportedFeatureError): old.call_command('isolated')
                for version in ('dt3', 'dt4'):
                    self.assertIn('isolatedCmd', DEVONthink(terminology=version).terminology.commands)
            self.assertEqual(ae, [])
        finally:
            COMMANDS.pop('isolatedCmd', None)

    def test_live_slot_is_shared_and_released_without_application_events(self):
        from live_support import live_slot
        # Exercise the real flock behavior without occupying a running live suite's lock.
        with tempfile.TemporaryDirectory() as directory, patch('live_support.LOCK_PATH', Path(directory) / 'live.lock'):
            with live_slot():
                with self.assertRaisesRegex(RuntimeError, 'Another DEVONthink live run'):
                    with live_slot(): pass
            with live_slot(): pass

    def test_actual_blocked_runs_cannot_be_published_as_core_passes(self):
        from check_live_matrix import validate
        paths = sorted((ROOT / 'docs/compatibility').glob('dt*/blocked-*.json'))
        self.assertEqual({p.parent.name for p in paths}, {'dt3', 'dt4'})
        for path in paths:
            with self.subTest(target=path.parent.name):
                data = json.loads(path.read_text())
                self.assertEqual(data['metadata']['target'], path.parent.name)
                self.assertEqual(data['results'], [])
                self.assertEqual(data['preflight_events'][-1]['code'], -1712)
                with self.assertRaisesRegex(ValueError, 'Incomplete version-specific core coverage'):
                    validate(data, require_hygiene=False)

    def test_search_preserves_existing_arguments_and_returns_record_list(self):
        self.assertEqual(str(inspect.signature(DEVONthink.search)),
            "(self, query: 'str', in_: 'Record | Database | None' = None, comparison: 'str | EnumValue | None' = None, exclude_subgroups: 'bool' = False) -> 'RecordList'")

    def test_enum_names_match_the_public_dictionary_and_round_trip(self):
        from pydt4.sdef import TerminologyProfile, enum_name, resolve_enum

        source = json.loads((ROOT / 'docs/compatibility/dictionaries.json').read_text())
        for version in (None, 'dt3', 'dt4'):
            profile = TerminologyProfile(version or 'dt3')
            lookup, resolve = (profile.enum_name, profile.resolve_enum) if version else (enum_name, resolve_enum)
            enums = source['dt4']['enums'] if version == 'dt4' else source['dt3_extensions']['enums'] | source['dt3']['enums']
            by_domain_code = {enum['code']: enum['values'] for enum in enums.values()}
            for domain, spec in profile.enumerations.items():
                public = {entry['code']: entry['name'] for entry in by_domain_code[spec['AppleEventCode']].values()}
                for code in set(spec['Enumerators'].values()):
                    with self.subTest(version=version, domain=domain, code=code):
                        label = lookup(domain, code)
                        self.assertEqual(label, public[code])  # A scriptSuite key is valid only if it is also the public name.
                        self.assertEqual(resolve(domain, label), EnumValue(code))

    def test_bundled_delta_is_derived_from_synonyms_and_class_applicability(self):
        normalized = json.loads((ROOT / 'docs/compatibility/dictionaries.json').read_text())
        from pydt4._terminology_data import DEFINITIONS
        self.assertEqual(set(normalized), {'dt3', 'dt3_extensions', 'dt4'})
        # These two source hashes are pinned by historical live proofs. Extension
        # dictionaries belong in their own top-level entry, never in this baseline.
        self.assertEqual([source['file'] for source in normalized['dt3']['sources']],
                         ['DEVONthink 3.scriptSuite', 'DEVONthink 3.scriptTerminology'])
        self.assertIn('commands', normalized['dt3_extensions'])
        self.assertIn('enums', normalized['dt3_extensions'])
        self.assertEqual(differences(normalized['dt3'], normalized['dt4']), DEFINITIONS['dt4'])
        dt4 = normalized['dt4']
        self.assertEqual(dt4['classes']['DTpa']['inherits'], 'capp')
        self.assertEqual(dt4['commands']['coreclos']['result']['types'], [])
        window_args = dt4['commands']['DTpacd75']['parameters']
        self.assertIn('DTfc', codes(window_args['force']))
        self.assertNotIn('DTvi', {code for p in inherited(dt4['classes'], 'DTrc', 'properties').values() for code in codes(p)})
        self.assertIn('subs', {code for p in inherited(dt4['classes'], 'thwi', 'properties').values() for code in codes(p)})
        self.assertNotIn('subs', dt4['classes'])
        self.assertEqual(len(COMMANDS), 93)  # DT3 templates stay stable; DT4 additions are per-profile.
