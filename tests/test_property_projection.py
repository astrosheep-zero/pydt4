"""Offline pALL and search projection contracts using injected Apple Event replies."""
import unittest
import warnings
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from pydt4 import Database, ElementArray, Record, RecordList, SmartGroup, TagGroup, UnsupportedFeatureError
from pydt4.aevent import AERecord, EnumValue, id_spec, make_apple_event_error, pack, unpack
from pydt4.objc import autorelease_pool
from test_suites_and_properties import client, event_code, selected


class PropertyProjectionTests(unittest.TestCase):
    def test_all_properties_decode_native_aliases_and_skip_omitted_content(self):
        date = datetime(2026, 1, 1, tzinfo=timezone.utc)
        omitted = ('DTpl', 'DTri', 'mkds', 'conT', 'tdta', 'shts', 'DNav', 'pgPD', 'DTth', 'imaA', 'ctxt')
        for version, type_code, date_code in [('dt3', 'DTty', 'DTda'), ('dt4', 'DTrp', 'ldt ')]:
            with self.subTest(version=version):
                app, events, replies = client(version)
                rec = Record(app._bridge, id_spec('DTrc', 1))
                raw = AERecord.fromkeys(omitted, EnumValue('msng'))
                raw.update({type_code: EnumValue('mkdn'), date_code: date, 'DTso': 0.75,
                            'tdta': b'available', 'DTrm': EnumValue('msng'), 'zzzz': 'unknown'})
                replies.extend([pack(raw), pack(raw)])
                self.assertEqual(rec.properties, {'record_type': 'markdown', 'type': 'markdown',
                                                  'date': date, 'score': 0.75, 'data': b'available', 'reminder': None})
                self.assertEqual(rec.get_properties(['record_type', 'date']),
                                 {'record_type': 'markdown', 'date': date})
                self.assertEqual([selected(event).code for event in events], ['pALL', 'pALL'])

    def test_enum_property_preserves_code_from_another_domain(self):
        app, _, replies = client('dt4')
        rec = Record(app._bridge, id_spec('DTrc', 1))
        unknown = EnumValue('gtag')
        replies.append(pack(unknown))
        self.assertEqual(rec.type, unknown)

    def test_mixed_projection_uses_pall_and_direct_content_in_request_order(self):
        app, events, replies = client('dt4')
        rec = Record(app._bridge, id_spec('DTrc', 1))
        replies.extend([pack(AERecord(UUID='doc', pnam='Fixture', DTpl=EnumValue('msng'))), pack('real body')])
        fields = ['plain_text', 'uuid', 'name', 'uuid']
        result = rec.get_properties(fields)
        self.assertEqual(list(result), ['plain_text', 'uuid', 'name'])
        self.assertEqual(result, {'uuid': 'doc', 'name': 'Fixture', 'plain_text': 'real body'})
        self.assertEqual([selected(event).code for event in events], ['pALL', 'DTpl'])

    def test_missing_pall_key_falls_back_but_present_missing_value_is_decoded(self):
        app, events, replies = client('dt4')
        rec = Record(app._bridge, id_spec('DTrc', 1))
        replies.extend([pack(AERecord(pnam='Fixture', DTrm=EnumValue('msng'))), pack('doc')])
        self.assertEqual(rec.get_properties(['name', 'uuid', 'reminder']),
                         {'name': 'Fixture', 'uuid': 'doc', 'reminder': None})
        self.assertEqual([selected(event).code for event in events], ['pALL', 'UUID'])

    def test_empty_or_invalid_requests_send_no_events(self):
        app, events, _ = client('dt4')
        rec = Record(app._bridge, id_spec('DTrc', 1))
        self.assertEqual(rec.get_properties([]), {})
        with self.assertRaisesRegex(AttributeError, 'children'):
            rec.get_properties(['uuid', 'name', 'children'])
        with self.assertRaises(UnsupportedFeatureError):
            rec.get_properties(['uuid', 'name', 'state_visibility'])
        self.assertEqual(events, [])
        with self.assertRaisesRegex(RuntimeError, '^Detached AEObject has no AEBridge$'):
            Record(None, None).get_properties([])

    def test_single_reliable_field_uses_direct_get_even_with_duplicates_or_content(self):
        app, events, replies = client('dt4')
        rec = Record(app._bridge, id_spec('DTrc', 1))
        replies.extend([pack('doc'), pack('real body')])
        self.assertEqual(rec.get_properties(['uuid', 'uuid', 'plain_text']),
                         {'uuid': 'doc', 'plain_text': 'real body'})
        self.assertEqual([selected(event).code for event in events], ['UUID', 'DTpl'])

        events.clear()
        replies.extend([pack(['ID', 'Title']), pack([['1', 'Alpha']])])
        self.assertEqual(rec.get_properties(['columns', 'cells']),
                         {'columns': ['ID', 'Title'], 'cells': [['1', 'Alpha']]})
        self.assertEqual([selected(event).code for event in events], ['DTcl', 'DTce'])

        events.clear()
        date = datetime(2026, 3, 15, tzinfo=timezone.utc)
        replies.extend([pack(AERecord(UUID='doc', pnam='Paper', DTdd=EnumValue('msng'),
                                      DTdm=EnumValue('msng'), Ddoi=EnumValue('msng'))),
                        pack(date), pack('$499.00'), pack('10.1000/xyz')])
        self.assertEqual(rec.get_properties(['uuid', 'name', 'document_date', 'document_amount',
                                             'digital_object_identifier']),
                         {'uuid': 'doc', 'name': 'Paper', 'document_date': date,
                          'document_amount': '$499.00', 'digital_object_identifier': '10.1000/xyz'})
        self.assertEqual([selected(event).code for event in events], ['pALL', 'DTdd', 'DTdm', 'Ddoi'])

    def test_rich_lists_match_scalar_dates_and_preserve_nested_types(self):
        from datetime import timedelta

        zone = timezone(timedelta(hours=5, minutes=30))
        dates = [datetime(1903, 12, 1, tzinfo=zone), datetime(2024, 11, 3, 8, 30, tzinfo=timezone.utc),
                 datetime(2024, 11, 3, 9, 30, tzinfo=timezone.utc)]
        with autorelease_pool():
            expected = [unpack(pack(date)) for date in dates]
            self.assertEqual(unpack(pack(dates)), expected)
            self.assertEqual(unpack(pack([[], ['日本語', '🏷'], [dates, None, True, b'raw', 'x' * 5000]])),
                             [[], ['日本語', '🏷'], [expected, None, True, b'raw', 'x' * 5000]])

    def test_native_columns_use_typed_replies_and_keep_empty_container_fallback(self):
        app, events, replies = client('dt3')
        bridge, sender = app._bridge, app._bridge.sender
        bridge.sender = None
        collection = app.databases.by_id(1).contents
        fields = ['name', 'record_type']
        date = datetime(2026, 1, 1, tzinfo=timezone.utc)
        with patch.object(bridge, 'send_event', side_effect=lambda e: sender(e, bridge.timeout)), \
                patch.object(bridge, '_send_queued') as queue:
            queue.return_value = ['First', [EnumValue('mkdn')], [date]]
            self.assertEqual(collection[[*fields, 'modification_date']], [
                {'name': 'First', 'record_type': 'markdown', 'modification_date': date},
            ])
            self.assertEqual([unpack(spec.param('seld')).code for _, _, spec, _ in queue.call_args.args[0]],
                             ['pnam', 'DTty', 'DTmo'])
            missing = make_apple_event_error(-1728)
            queue.return_value = [missing, None]
            replies.append(pack(AERecord()))
            self.assertEqual(collection[fields], [])
            self.assertEqual(events[-1].param('----').data, collection._container.data)
            queue.return_value = [['First'], []]
            with self.assertRaisesRegex(ValueError, 'different lengths'):
                collection[fields]

    def test_database_records_warns_only_for_instance_access(self):
        app, events, _ = client('dt4')
        db = app.databases[0]
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always')
            self.assertEqual(Database.records.want, 'DTrc')
        self.assertEqual(caught, [])
        with self.assertWarnsRegex(DeprecationWarning, r'DTrc.*Database\.contents.*Database\.root\.children'):
            records = db.records
        self.assertIsInstance(records, ElementArray)
        self.assertEqual(records._want, 'DTrc')
        self.assertIsInstance(records[0], Record)
        self.assertEqual(events, [])


class RecordListTests(unittest.TestCase):
    def test_search_projection_keeps_result_order_and_uses_only_hit_specifiers(self):
        app, events, replies = client('dt4')
        db = Database(app._bridge, id_spec('DTkb', 5))
        specs = [id_spec('DTrc', 9), id_spec('DTrc', 2)]
        replies.extend([id_spec('DTrc', 1), pack(specs)])
        hits = db.search('needle')
        self.assertIsInstance(hits, RecordList)
        self.assertIsInstance(hits, list)
        self.assertIsInstance(hits[-1], Record)
        self.assertIsInstance(hits[:0], RecordList)
        self.assertEqual(hits[::-1], [hits[1], hits[0]])
        self.assertIsInstance(hits[::-1], RecordList)
        events.clear()
        replies.extend([pack(AERecord(UUID='nine', pnam='First', DTso=0.75)),
                        pack(AERecord(UUID='two', pnam='Second', DTso=0.5))])
        self.assertEqual(hits[['uuid', 'name', 'score']], [
            {'uuid': 'nine', 'name': 'First', 'score': 0.75},
            {'uuid': 'two', 'name': 'Second', 'score': 0.5},
        ])
        self.assertEqual([event_code(event) for event in events], [('core', 'getd')] * 2)
        self.assertEqual([selected(event).code for event in events], ['pALL', 'pALL'])
        self.assertEqual([event.param('----').coerce('reco').keyword('from').data for event in events],
                         [spec.data for spec in specs])
        events.clear()
        replies.extend([pack(EnumValue('mkdn')), pack(EnumValue('pdf '))])
        self.assertEqual(hits['type'], ['markdown', 'PDF document'])
        self.assertEqual([selected(event).code for event in events], ['DTty', 'DTty'])
        events.clear()
        self.assertEqual(hits[[]], [{}, {}])
        self.assertEqual(events, [])

    def test_native_search_pipeline_uses_hit_slots_and_original_zero_or_missing_rules(self):
        app, events, replies = client('dt3')
        bridge, sender = app._bridge, app._bridge.sender
        bridge.sender = None
        specs = [id_spec('DTrc', i, id_spec('DTkb', 5)) for i in (9, 2, 9)]
        replies.append(pack(specs))
        with patch.object(bridge, 'send_event', side_effect=lambda e: sender(e, bridge.timeout)), \
                patch.object(bridge, '_send_queued') as queue:
            hits = app.search('needle')
            rows = [{'pnam': 'First', 'DTso': 0.75}, {'pnam': 'Second', 'DTso': 0.0}, {'pnam': 'First'}]
            queue.side_effect = [rows, ['body 1', 'body 2', 'body 1', 0.75]]
            fields = ['plain_text', 'name', 'score', 'name']
            result = hits[fields]
            self.assertEqual(result, [{'plain_text': 'body 1', 'name': 'First', 'score': 0.75},
                                      {'plain_text': 'body 2', 'name': 'Second', 'score': 0.0},
                                      {'plain_text': 'body 1', 'name': 'First', 'score': 0.75}])
            self.assertEqual(list(result[0]), fields[:3])
            self.assertEqual(queue.call_count, 2)
            pall_jobs, = queue.call_args_list[0].args
            self.assertEqual(queue.call_args_list[0].kwargs, {'reco_keys': ('pnam', 'DTso')})
            self.assertEqual([unpack(spec.param('seld')).code for _, _, spec, _ in pall_jobs], ['pALL'] * 3)
            self.assertEqual([spec.param('from').data for _, _, spec, _ in pall_jobs], [s.data for s in specs])
            followup_jobs, = queue.call_args_list[1].args
            self.assertEqual([unpack(spec.param('seld')).code for _, _, spec, _ in followup_jobs],
                             ['DTpl', 'DTpl', 'DTpl', 'DTso'])
            self.assertEqual(len(events), 1)  # Zero extra synchronous fallbacks!
            queue.side_effect = None

            queue.return_value = [0.75, 0.0, 0.75]
            self.assertEqual(hits['score'], [0.75, 0.0, 0.75])
            self.assertEqual([unpack(spec.param('seld')).code for _, _, spec, _ in queue.call_args.args[0]],
                             ['DTso'] * 3)
            denied = make_apple_event_error(-1743)
            queue.return_value = [None, denied, rows[2]]
            with self.assertRaisesRegex(ValueError, 'properties reply is not a record'):
                hits[['name', 'score']]
            queue.return_value = [rows[0], denied, rows[2]]
            with self.assertRaises(type(denied)) as raised:
                hits[['name', 'score']]
            self.assertIs(raised.exception, denied)

    def test_invalid_fields_are_rejected_even_for_empty_lists(self):
        hits = RecordList()
        self.assertEqual(hits['name'], [])
        self.assertEqual(hits[['name']], [])
        with self.assertRaises(AttributeError):
            hits['children']
        with self.assertRaises(AttributeError):
            hits[['name', 'children']]
        with self.assertRaises(TypeError):
            hits[['name', 42]]

    def test_record_commands_wrap_empty_and_nonempty_lists_and_preserve_none(self):
        app, events, replies = client('dt4')
        spec = id_spec('DTrc', 9)
        rec = Record(app._bridge, spec)
        calls = [(app.search, 'needle'), (app.classify, rec), (app.compare, rec),
                 (app.lookup_comment, 'comment'), (app.lookup_file, 'file'),
                 (app.lookup_path, Path('/tmp/file')), (app.lookup_url, 'https://example.com'),
                 (app.lookup_records_with_content_hash, 'abc')]
        for method, arg in calls:
            with self.subTest(method=method.__name__):
                before = len(events)
                replies.append(pack([spec]))
                records = method(arg)
                self.assertIsInstance(records, RecordList)
                self.assertIs(records[0]._bridge, app._bridge)
                self.assertEqual(records[0]._spec.data, spec.data)
                replies.append(pack([]))
                empty = method(arg)
                self.assertIsInstance(empty, RecordList)
                self.assertEqual(empty, [])
                self.assertEqual(method(arg), [])
                self.assertEqual(len(events), before + 3)
        replies.append(pack(EnumValue('msng')))
        self.assertEqual(app.lookup_records_with_content_hash('abc'), [])

    def test_mixed_record_subclasses_stay_pipelined_and_get_records_with_uuids_batches(self):
        app, _, _ = client('dt4')
        bridge = app._bridge
        bridge.sender = None
        db = Database(bridge, id_spec('DTkb', 1))
        mixed_specs = [id_spec('DTcn', 1), id_spec('DTsg', 2), id_spec('DTta', 3)]
        with patch.object(bridge, '_send_queued') as queue:
            queue.side_effect = [
                [unpack(s, bridge) for s in mixed_specs[:2]] + [make_apple_event_error(-1728), unpack(mixed_specs[2], bridge)],
                [{'UUID': 'u1', 'pnam': 'Doc'}, {'UUID': 'u2', 'pnam': 'Smart'}, {'UUID': 'u3', 'pnam': 'Tag'}],
            ]
            found = app.get_records_with_uuids(['u1', 'u2', 'missing', 'u3'], in_=db)
            self.assertEqual([type(r) for r in found], [Record, SmartGroup, TagGroup])
            projected = found[['uuid', 'name']]
            self.assertEqual(projected, [
                {'uuid': 'u1', 'name': 'Doc'},
                {'uuid': 'u2', 'name': 'Smart'},
                {'uuid': 'u3', 'name': 'Tag'},
            ])
            self.assertEqual(queue.call_count, 2)
            self.assertEqual(queue.call_args_list[1].kwargs, {'reco_keys': ('UUID', 'pnam')})
