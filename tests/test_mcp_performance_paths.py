import ctypes as C
import json
import os
import plistlib
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import pydt4.aevent as ae
from pydt4 import DEVONthink, Record
from pydt4.mcp.context import MCPContext, cancellation_scope, smart_rules_enabled
from pydt4.mcp.protocol import StatelessDispatcher
from pydt4.mcp.schema import ToolDomainError
from test_mcp_core import FakeApp
from test_suites_and_properties import client, event_code


class SmartRulePreflightTests(unittest.TestCase):
    def test_default_and_environment_precedence(self):
        for env, enabled in [({}, False), ({'PYDT4_MCP_AUTO_SMART_RULES': '1'}, True),
                             ({'PYDT4_MCP_SMART_RULES': 'yes'}, True),
                             ({'PYDT4_MCP_AUTO_SMART_RULES': '1', 'PYDT4_MCP_SMART_RULES': 'off'}, False),
                             ({'PYDT4_MCP_DISABLE_SMART_RULES': '1', 'PYDT4_MCP_SMART_RULES': 'on'}, False)]:
            with self.subTest(env=env), patch.dict(os.environ, env, clear=True):
                self.assertIs(smart_rules_enabled(), enabled)
                self.assertIs(MCPContext(FakeApp()).auto_smart_rules, enabled)

    def test_plist_skip_and_fail_open(self):
        app = DEVONthink(terminology='dt4')
        ctx = MCPContext(app, auto_smart_rules=True)
        scope = '81B3037A-43DB-4938-9CC5-5C4171660174'
        dbid = b'DBID' + len(scope).to_bytes(4, 'big') + scope.encode('utf-16-be')

        def blob(mask):
            return b'\0' * 58 + dbid + b'KSTPKEVE' + mask.to_bytes(8, 'big') + b'KACTKSTPKSTP'

        def write(path, payload):
            tmp = path.with_suffix('.new')
            tmp.write_bytes(plistlib.dumps([{'data': payload}, {'Enabled': False, 'data': b'opaque'}]))
            tmp.replace(path)

        fake = FakeApp()
        rec = fake.record('note', parent=fake.incoming_group)
        with tempfile.TemporaryDirectory() as root, patch.object(app, '_support_root', return_value=Path(root)), \
                patch.object(DEVONthink, 'dispatch_rule_event', wraps=fake.dispatch_rule_event) as dispatch, \
                patch.object(MCPContext, 'assert_visible'), patch.object(MCPContext, 'resolve_record') as lookup:
            path = Path(root) / 'SmartRules.plist'
            targets = [(rec.uuid, ['rename event'])]
            write(path, blob(0x100001))
            self.assertEqual(app.smart_rules()[0]['database_ids'], [scope])
            self.assertEqual(ctx.dispatch_after_write(targets, live={rec.uuid: rec}).attempted_calls, 0)
            dispatch.assert_not_called()
            for suspect in (blob(0x100003), b'opaque', None):
                if suspect is None:
                    path.unlink()
                else:
                    write(path, suspect)
                out = ctx.dispatch_after_write(targets, live={rec.uuid: rec})
                self.assertEqual(out.attempted_calls, 1)
                self.assertIs(dispatch.call_args.args[0], rec)
            lookup.assert_not_called()


class ProjectionTests(unittest.TestCase):
    def test_named_database_properties_are_read_once_per_request(self):
        app, seen, replies = client('dt4')
        ctx = MCPContext(app)
        props = ae.AERecord({'ID  ': 42, 'UUID': 'uuid', 'pnam': 'BenchDB', 'DTxi': False})
        with cancellation_scope(lambda: False):
            replies.append(ae.pack(props))
            db = ctx.resolve_database('BenchDB')
            ctx.assert_db_visible(db)
            self.assertIs(ctx.resolve_database('BenchDB'), db)
        with cancellation_scope(lambda: False):
            replies.append(ae.pack(props))
            ctx.resolve_database('BenchDB')
        self.assertEqual([event_code(event) for event in seen], [('core', 'getd')] * 2)
        for event in seen:
            spec = event.param('----').coerce('reco')
            owner = spec.keyword('from').coerce('reco')
            self.assertEqual(ae.unpack(spec.keyword('seld')).code, 'pALL')
            self.assertEqual(ae.unpack(owner.keyword('form')).code, 'test')
        with cancellation_scope(lambda: False):
            duplicate = props | {'ID  ': 43, 'UUID': 'another-uuid'}
            replies.append(ae.pack([props, ae.AERecord(duplicate)]))
            with self.assertRaisesRegex(Exception, 'Database is unavailable'):
                ctx.resolve_database('BenchDB')

    def test_database_selector_fallback_pins_ids_before_reading_uuid(self):
        app, seen, replies = client('dt4')
        uid = 'd7f2586d-183c-4950-afd9-1eca29c90ee5'
        replies.extend(map(ae.pack, [None, [9, 4],
            ae.AERecord({'ID  ': 9, 'UUID': 'unrelated', 'DTxi': False}),
            ae.AERecord({'ID  ': 4, 'UUID': uid, 'DTxi': False})]))
        db = MCPContext(app).resolve_database(uid.upper())
        self.assertEqual(db._spec.data, app.databases.by_id(4)._spec.data)
        self.assertEqual([ae.unpack(e.param('----').param('seld')).code for e in seen],
                         ['pALL', 'ID  ', 'pALL', 'pALL'])

    def test_paginate_records_streams_waves_and_unpacks_only_requested_fourccs(self):
        app, _, _ = client('dt4')
        bridge = app._bridge
        ctx = MCPContext(app, include_excluded=True)
        db = app.databases.by_id(42)
        groups = [db.parents.by_id(12), db.parents.by_id(7), db.parents.by_id(12)]
        raw_12 = ae.pack(ae.AERecord({'ID  ': 12, 'UUID': '12', 'DTkb': db, 'pnam': 'Group 12', 'zzzz': 'ignored'}))
        raw_7 = ae.pack(ae.AERecord({'ID  ': 7, 'UUID': '7', 'DTkb': db, 'pnam': 'Group 7', 'zzzz': 'ignored'}))
        self.assertEqual(ae.unpack(raw_12, bridge, reco_keys=frozenset({'UUID', 'pnam'})),
                         {'UUID': '12', 'pnam': 'Group 12'})

        wave_keys = []
        def fake_pipeline(jobs, *, reco_keys=None):
            wave_keys.append(reco_keys)
            out = []
            for _, _, spec, _ in jobs:
                rid = ae.unpack(spec.param('from').param('seld'))
                row = {'ID  ': rid, 'UUID': str(rid), 'DTkb': db, 'DTxi': False, 'DTnr': 0,
                       'DTrp': ae.EnumValue('DTgr'), 'pnam': f'Group {rid}'}
                out.append({k: v for k, v in row.items() if reco_keys is None or k in reco_keys or
                            (k == 'DTrp' and 'DTty' in reco_keys)})
            return out

        with patch.object(bridge, 'pipeline', side_effect=fake_pipeline):
            rows = ctx.filter_visible_records_with_props(groups, fields=('name',))
            self.assertEqual([props['uuid'] for _, props in rows], ['12', '7', '12'])
            self.assertEqual(len(wave_keys), 1)
            self.assertIn('pnam', wave_keys[0])

            wave_keys.clear()
            many = [db.contents.by_id(i) for i in range(70)]
            page = ctx.paginate_records(many, ('name',), offset=0, limit=2)
            self.assertEqual((page['total_visible'], page['has_more']), (70, True))
            self.assertEqual([r['uuid'] for r in page['items']], ['0', '1'])
            # Wave 0 (0..31) overlaps [0, 2) and unpacks 'pnam'; waves 1 & 2 (32..69) unpack auth keys only!
            self.assertEqual(len(wave_keys), 3)
            self.assertIn('pnam', wave_keys[0])
            self.assertNotIn('pnam', wave_keys[1])
            self.assertNotIn('pnam', wave_keys[2])

    def test_filtered_selection_never_joins_changing_columns(self):
        app, seen, replies = client('dt4')
        db = app.databases.by_id(42)
        records = db.contents.whose(Record.unread == True)
        rows = [ae.AERecord({'UUID': name, 'ID  ': i, 'DTkb': db, 'pnam': name, 'DTxi': hidden, 'DTnr': 0})
                for i, name, hidden in [(1, 'first', False), (2, 'hidden', True)]]
        replies.extend(map(ae.pack, [rows, ae.AERecord({'UUID': 'db', 'DTxi': False}), 0, 0]))
        result = MCPContext(app).project_collection(records, ['name'], verified_db=db)
        self.assertEqual(result['items'], [{'uuid': 'first', 'name': 'first'}])
        self.assertEqual(ae.unpack(seen[0].param('----').param('seld')).code, 'pALL')
        self.assertEqual(len(seen), 4)

    def test_scoped_lookup_keys_rows_by_uuid_and_falls_back_only_for_missing_records(self):
        app, seen, replies = client('dt3')
        db = app.databases.by_id(42)
        def row(i):
            return ae.AERecord({'ID  ': i, 'UUID': str(i), 'pnam': f'item {i}', 'DTkb': db})
        # Duplicate UUID 2 is ambiguous, UUID 3 is absent from contents (a group).
        replies.extend([ae.pack([row(4), row(1), row(2), row(2)]), db.contents.by_id(2)._spec,
                        db.parents.by_id(3)._spec, ae.pack(row(2)), ae.pack(row(3))])
        pairs, failures = MCPContext(app)._resolve_records_with_props(
            ['1', '2', '3', '4'], db=db, _raw_props=('uuid', 'database', 'name'))
        self.assertEqual(failures, [])
        self.assertEqual([props['name'] for _, props in pairs], [f'item {i}' for i in range(1, 5)])
        self.assertEqual([event_code(e)[1] for e in seen], ['getd', 'cd86', 'cd86', 'getd', 'getd'])
        self.assertEqual([ae.unpack(e.param('----')) for e in seen[1:3]], ['2', '3'])

    def test_live_entire_database_export_scope_uses_server_counts_instead_of_per_record_walk(self):
        app, seen, replies = client('dt4')
        ctx = MCPContext(app, include_excluded=True)
        db = app.databases.by_id(1)
        root = db.parents.by_id(2)
        db_props = ae.AERecord({'ID  ': 1, 'UUID': 'db1', 'DTxi': False})
        root_props = ae.AERecord({'ID  ': 2, 'UUID': 'root', 'DTkb': db, 'DTxi': False, 'DTnr': 0,
                                  'DTrp': ae.EnumValue('DTgr'), 'DTlo': '/'})
        # assert_db_visible(db) + 4 collection excluded cnte + root properties (reusing clean_dbs) + 4 replicant uuid cols
        replies.extend([ae.pack(db_props), ae.pack(0), ae.pack(0), ae.pack(0), ae.pack(0),
                        ae.pack(root_props), ae.pack([]), ae.pack([]), ae.pack([]), ae.pack([])])
        ctx.assert_export_scope(db, root, entire_database=True)
        self.assertNotIn(('DTpa', 'cd86'), [event_code(e) for e in seen])
        self.assertEqual([event_code(e) for e in seen].count(('core', 'cnte')), 4)

    def test_trash_records_safely_batches_preflight_and_caches_trash_group(self):
        app, seen, replies = client('dt4')
        bridge, sender = app._bridge, app._bridge.sender
        bridge.sender = None
        ctx = MCPContext(app, auto_smart_rules=False)
        db = app.databases.by_id(1)
        trash = db.parents.by_id(99)
        r1, r2 = db.contents.by_id(10), db.contents.by_id(11)
        db_props = ae.AERecord({'ID  ': 1, 'UUID': 'db1', 'DTxi': False, 'DTtg': trash})
        trash_props = ae.AERecord({'ID  ': 99, 'UUID': 'trash', 'DTkb': db, 'DTxi': False, 'DTnr': 0})
        row = lambda rid, uid, loc: {'ID  ': rid, 'UUID': uid, 'DTkb': db, 'DTxi': False, 'DTnr': 0,
                                     'DTrp': ae.EnumValue('mkdn'), 'DTtt': ae.EnumValue('ntag'), 'DTlo': loc}
        wave_calls = []

        def fake_queued(jobs, **kw):
            wave_calls.append(len(jobs))
            code = jobs[0][:2]
            if code == ('DTpa', 'cd86'):
                return [r1, r2]
            if code == ('core', 'cnte'):
                return [0, 0]
            return [row(10, 'u1', '/Inbox'), row(11, 'u2', '/Inbox')]

        # Sync events: db pALL, trash pALL, move(r1), post-move pALL(r1), move(r2), post-move pALL(r2)
        replies.extend([
            ae.pack(db_props), ae.pack(trash_props),
            r1._spec, ae.pack(ae.AERecord(row(10, 'u1', '/Trash'))),
            r2._spec, ae.pack(ae.AERecord(row(11, 'u2', '/Trash'))),
        ])
        with patch.object(bridge, 'send_event', side_effect=lambda e: sender(e, bridge.timeout)), \
                patch.object(bridge, '_send_queued', side_effect=fake_queued):
            outcomes, failures, halted = ctx.trash_records_safely(['u1', 'u2'])
        self.assertFalse(halted)
        self.assertEqual(failures, [])
        self.assertEqual([o['write'] for o in outcomes], ['committed', 'committed'])
        self.assertEqual(wave_calls, [2, 2, 2])  # 1 lookup wave + 1 pALL wave + 1 ancestor-cnte wave
        self.assertEqual([event_code(e) for e in seen],
                         [('core', 'getd'), ('core', 'getd'),
                          ('core', 'move'), ('core', 'getd'),
                          ('core', 'move'), ('core', 'getd')])

    def test_get_record_relations_pipelines_array_uuids_and_deduplicates_targets(self):
        app, _, _ = client('dt4')
        bridge = app._bridge
        bridge.sender = None
        ctx = MCPContext(app)
        db = app.databases.by_id(1)
        rec = db.contents.by_id(10)
        target = db.contents.by_id(20)
        t_row = {'ID  ': 20, 'UUID': 'shared', 'DTkb': db, 'DTxi': False, 'DTnr': 0,
                 'DTrp': ae.EnumValue('mkdn'), 'DTtt': ae.EnumValue('ntag'), 'pnam': 'Shared Note'}
        waves = []

        def fake_queued(jobs, **kw):
            waves.append((jobs[0][:2], len(jobs)))
            if jobs[0][:2] == ('core', 'getd') and len(jobs) == 5:
                return [['shared'], ['shared'], ['shared'], [], ['shared']]
            return [0, 0]

        with patch.object(MCPContext, 'resolve_record', return_value=rec), \
                patch.object(MCPContext, 'assert_db_visible'), \
                patch.object(bridge, '_send_queued', side_effect=fake_queued), \
                patch.object(bridge, 'event', side_effect=[
                    [],      # rec.duplicates
                    target,  # single deduplicated getRecordWithUUID('shared')
                    t_row,   # single deduplicated pALL('shared')
                    ['WikiTarget'],  # rec.unlinked_wiki_links
                ]):
            _, reply = StatelessDispatcher(ctx).dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {
                'name': 'dt_get_record_relations', 'arguments': {'uuid': 'doc', 'fields': ['name']},
            }})
        data = reply['result']['structuredContent']
        for kind in ('incoming_references', 'outgoing_references', 'incoming_wiki_references', 'parents'):
            self.assertEqual(data[kind], [{'uuid': 'shared', 'name': 'Shared Note'}])
        self.assertEqual(data['outgoing_wiki_references'], [])
        self.assertEqual(data['unlinked_wiki_links'], ['WikiTarget'])
        self.assertEqual(waves[0], (('core', 'getd'), 5))  # All 5 ElementArray UUID columns in 1 wave!

    def test_collection_fallback_pins_uuids_and_keeps_fatal_errors(self):
        app, _, replies = client('dt3')
        db = app.databases.by_id(42)
        ctx = MCPContext(app)
        records = db.contents.whose(Record.name != '')
        replies.extend([ae.pack(None), ae.pack(['first']), db.contents.by_id(1)._spec,
                        ae.pack(ae.AERecord({'ID  ': 1, 'UUID': 'first', 'pnam': 'First', 'DTkb': db}))])
        self.assertEqual(ctx.project_collection(records, ['name'], verified_db=db)['items'],
                         [{'uuid': 'first', 'name': 'First'}])
        for code in (-1743, -1712):
            error = ae.make_apple_event_error(code)
            with patch.object(app._bridge, 'event', side_effect=error), self.assertRaises(type(error)):
                ctx.project_collection(records, ['name'], verified_db=db)
        with cancellation_scope(lambda: True), self.assertRaisesRegex(ToolDomainError, 'cancelled'):
            ctx.project_collection(records, ['name'], verified_db=db)


class PipelineTests(unittest.TestCase):
    def test_mock_sender_errors_are_isolated_and_writes_are_rejected(self):
        app, _, replies = client('dt4')
        bridge = app._bridge
        send = bridge.sender
        times = []

        def mock_sender(event, timeout):
            index = ae.unpack(event.param('----'))
            times.append(timeout)
            if index == 1:
                raise ae.make_apple_event_error(-1728)
            replies.append(ae.pack(index))
            return send(event, timeout)

        bridge.sender = mock_sender
        values = bridge.pipeline([('core', 'getd', i, {}) for i in range(34)])
        self.assertEqual(values[:1] + values[2:], [0, *range(2, 34)])
        self.assertIsInstance(values[1], ae.AppleEventObjectNotFoundError)
        self.assertEqual(times, [bridge.timeout] * 34)
        with self.assertRaises(ValueError):
            bridge.pipeline([('core', 'setd', None, {})])

    def test_native_slots_use_return_id_and_expire_individually(self):
        bridge = ae.AEBridge(terminology='dt4', timeout=0.1)
        queued = []
        clock = [0.0]

        @contextmanager
        def transport(receiver, capacity):
            self.assertEqual(capacity, 32)
            def drain(seconds):
                while queued:
                    receiver(ae.send(queued.pop().ptr, 'aeDesc'))
                clock[0] += seconds + 0.01
            with patch.object(ae, '_run_queued_replies', side_effect=drain):
                yield C.c_uint32(1)

        make_event = bridge._make_event
        def send_event(event, reply, flags, ticks):
            self.assertEqual(flags, 0x22)
            descriptor = descriptors[event]
            index = ae.unpack(descriptor.param('----'))
            if index == 1:
                return 0  # dropped reply
            response = make_event('aevt', 'ansr', None, {}, ae.unpack(descriptor.attribute('rtid')))
            response.put_param('----' if index != 2 else 'errn', ae.pack(index if index != 2 else -1743))
            queued.append(response)
            return 0

        descriptors = {}
        def request(*args):
            event = make_event(*args)
            descriptors[ae.send(event.ptr, 'aeDesc')] = event
            return event

        with patch.object(bridge, '_make_event', side_effect=request), patch.object(ae, '_queued_replies', transport), \
                patch.object(ae, '_AESendMessage', side_effect=send_event), patch.object(ae, 'monotonic', lambda: clock[0]):
            results = bridge.pipeline([('core', 'getd', i, {}) for i in range(4)])
        self.assertEqual((results[0], results[3]), (0, 3))
        self.assertIsInstance(results[1], ae.AppleEventTimeoutError)
        self.assertIsInstance(results[2], ae.AppleEventPermissionError)
