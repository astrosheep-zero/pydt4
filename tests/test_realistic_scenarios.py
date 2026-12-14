"""Realistic multi-step SDK and MCP workflow scenarios consolidated from scenario brainstorming."""
from __future__ import annotations

import json
import plistlib
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from pydt4 import AppleEventObjectNotFoundError, Database, DEVONthink, Record, RecordList, SmartGroup, TagGroup
from pydt4.aevent import AERecord, EnumValue, id_spec, make_apple_event_error, pack, unpack
from pydt4.mcp.context import MCPContext
from pydt4.mcp.protocol import StatelessDispatcher
from test_mcp_core import FakeApp
from test_mcp_doc_ai import Contents
from test_mcp_protocol import modern, request
from test_suites_and_properties import client


class RealisticSDKScenarioTests(unittest.TestCase):
    def test_wave_scaling_by_length_and_omitted_pall_fields(self):
        """Assert Apple Event wave counts scale as O(columns) on ElementArray vs O(ceil(N/32)) on RecordList."""
        app, _, _ = client('dt4')
        bridge = app._bridge
        bridge.sender = None
        db = Database(bridge, id_spec('DTkb', 1))

        # 1. ElementArray multi-column read over 120 items: 1 pipelined wave of 3 column events.
        with patch.object(bridge, '_send_queued') as queue:
            queue.return_value = [
                [f'u-{i}' for i in range(120)],
                [f'Paper {i}' for i in range(120)],
                [i % 6 for i in range(120)],
            ]
            rows = db.contents[['uuid', 'name', 'rating']]
            self.assertEqual(len(rows), 120)
            self.assertEqual(rows[4], {'uuid': 'u-4', 'name': 'Paper 4', 'rating': 4})
            self.assertEqual(queue.call_count, 1)
            self.assertEqual(len(queue.call_args.args[0]), 3)

        # 2. RecordList over 70 mixed records (> 2 * _QUEUE_LIMIT=32) with an omitted pALL field (DOI):
        #    ceil(70 / 32) = 3 pALL waves, each followed by 1 Ddoi wave -> 6 waves total.
        classes = ('DTcn', 'DTsg', 'DTta')
        hits = RecordList(
            unpack(id_spec(classes[i % 3], i + 1), bridge) for i in range(70)
        )
        wave_sizes = []

        def fake_queue(events, *, reco_keys=None):
            n = len(events)
            wave_sizes.append((n, reco_keys))
            if reco_keys is not None:
                base = sum(size for size, keys in wave_sizes[:-1] if keys is not None)
                return [{'UUID': f'u-{base + j}', 'pnam': f'Title {base + j}'} for j in range(n)]
            base = sum(size for size, keys in wave_sizes[:-1] if keys is None)
            return [f'10.1000/doi-{base + j}' if (base + j) % 2 == 0 else EnumValue('msng') for j in range(n)]

        with patch.object(bridge, '_send_queued', side_effect=fake_queue):
            projected = hits[['uuid', 'name', 'digital_object_identifier']]
        self.assertEqual(len(projected), 70)
        self.assertEqual(projected[0], {'uuid': 'u-0', 'name': 'Title 0', 'digital_object_identifier': '10.1000/doi-0'})
        self.assertEqual(projected[1], {'uuid': 'u-1', 'name': 'Title 1', 'digital_object_identifier': None})
        self.assertEqual(projected[69], {'uuid': 'u-69', 'name': 'Title 69', 'digital_object_identifier': None})
        self.assertEqual(
            wave_sizes,
            [(32, ('UUID', 'pnam')), (32, None), (32, ('UUID', 'pnam')), (32, None), (6, ('UUID', 'pnam')), (6, None)],
        )

    def test_external_uuid_resync_preserves_identity_across_deleted_records(self):
        """Syncing external IDs maps missing/trashed items to None in 1 wave without zip misalignment."""
        app, _, _ = client('dt4')
        bridge = app._bridge
        bridge.sender = None
        db = Database(bridge, id_spec('DTkb', 1))
        external_ids = ['u-keep-1', 'u-deleted', 'u-smart-2', 'u-keep-1', 'u-msng']

        with patch.object(bridge, '_send_queued') as queue:
            queue.return_value = [
                unpack(id_spec('DTcn', 10), bridge),
                make_apple_event_error(-1728),
                unpack(id_spec('DTsg', 20), bridge),
                EnumValue('msng'),
            ]
            by_uuid = app.get_records_by_uuid(external_ids, in_=db)
            self.assertEqual(queue.call_count, 1)
            self.assertEqual(len(queue.call_args.args[0]), 4)  # duplicate u-keep-1 deduplicated

        self.assertEqual(list(by_uuid), ['u-keep-1', 'u-deleted', 'u-smart-2', 'u-msng'])
        self.assertIsInstance(by_uuid['u-keep-1'], Record)
        self.assertIsNone(by_uuid['u-deleted'])
        self.assertIsInstance(by_uuid['u-smart-2'], SmartGroup)
        self.assertIsNone(by_uuid['u-msng'])
        for bad in (['u-1', ''], ['u-1', None], [123]):
            with self.assertRaises(ValueError):
                app.get_records_by_uuid(bad)

    def test_collection_slice_and_find_tags_return_projectable_record_lists(self):
        """ElementArray slices and find_tags() return RecordList so callers can project columns directly."""
        app, events, replies = client('dt4')
        db = Database(app._bridge, id_spec('DTkb', 1))

        replies.append(pack(10))
        window = db.contents[2:5]
        self.assertIsInstance(window, RecordList)
        self.assertEqual(len(window), 3)
        for idx, uid in enumerate(('u-3', 'u-4', 'u-5')):
            replies.append(pack(AERecord(UUID=uid, pnam=f'Doc {idx + 3}')))
        self.assertEqual(window[['uuid', 'name']], [
            {'uuid': 'u-3', 'name': 'Doc 3'},
            {'uuid': 'u-4', 'name': 'Doc 4'},
            {'uuid': 'u-5', 'name': 'Doc 5'},
        ])

        replies.append(pack([id_spec('DTcn', 7), id_spec('DTta', 8)]))
        tagged = app.find_tags(['arxiv', 'unread'], in_=db)
        self.assertIsInstance(tagged, RecordList)
        self.assertEqual([type(r) for r in tagged], [Record, TagGroup])
        replies.append(pack(EnumValue('msng')))
        self.assertEqual(app.find_tags(['nonexistent'], in_=db), RecordList())
        self.assertTrue(events)

    def test_composed_whose_filter_tag_merge_and_replicant_move_workflow(self):
        """Compose boolean + enum + numeric whose filter, batch-append tags, mark read, and move a replicant."""
        app, events, replies = client('dt4')
        db = Database(app._bridge, id_spec('DTkb', 1))
        inbox = Record(app._bridge, id_spec('DTpr', 2))
        archive = Record(app._bridge, id_spec('DTpr', 3))

        pending = db.contents.whose(
            Record.unread & (Record.record_type == 'PDF document') & (Record.rating >= 4) & ~Record.locking
        )
        replies.extend([pack(['u-a', 'u-b']), pack(True), pack(None), pack(id_spec('DTcn', 99))])
        uuids = pending['uuid']
        self.assertEqual(uuids, ['u-a', 'u-b'])
        recs = [db.contents.by_id(u) for u in uuids]
        self.assertTrue(app.add_tags(['triaged-2026'], to=recs))
        pending['unread'] = False
        moved = app.move(recs[0], to=archive, from_=inbox)
        self.assertIsInstance(moved, Record)
        self.assertEqual(len(events), 4)


class RealisticMCPAgentScenarioTests(unittest.TestCase):
    def setUp(self):
        self.app = FakeApp('dt4')
        self.ctx = MCPContext(self.app, auto_smart_rules=True)
        self.dispatcher = StatelessDispatcher(self.ctx)

    def call(self, name, arguments=None, *, cancelled=lambda: False):
        return self.dispatcher.dispatch(
            request('tools/call', modern(name=name, arguments=arguments or {})),
            cancelled=cancelled,
        )

    def data(self, tool, **arguments):
        status, reply = self.call(tool, arguments)
        self.assertEqual(status, 200)
        result = reply['result']
        self.assertFalse(result['isError'], result)
        payload = json.loads(result['content'][0]['text'])
        if 'structuredContent' in result:
            self.assertEqual(result['structuredContent'], payload)
        return payload

    def tool_error(self, tool, **arguments):
        status, reply = self.call(tool, arguments)
        self.assertEqual(status, 200)
        result = reply['result']
        self.assertTrue(result['isError'], result)
        self.assertNotIn('structuredContent', result)
        return json.loads(result['content'][0]['text'])['error']

    def test_multipage_search_sort_read_truncation_path_lookup_and_batch_filing(self):
        """End-to-end inbox triage: sorted multi-page search -> collect UUIDs -> capped read -> path lookup -> batch file."""
        base = datetime(2026, 12, 1, tzinfo=timezone.utc)
        docs = []
        for i in range(6):
            rec = self.app.record(f'inv-{i}', parent=self.app.incoming_group, record_type='PDF document')
            rec.unread = True
            rec.tags = ['inbox']
            rec.addition_date = base + timedelta(days=i) if i != 2 else None
            rec.plain_text = f'Invoice #{i}: ' + ('line-item ' * 10 if i % 2 == 0 else 'short')
            docs.append(rec)
        secret = self.app.record('inv-secret', parent=self.app.incoming_group, record_type='PDF document', excluded=True)
        secret.unread = True
        secret.addition_date = base + timedelta(days=99)

        self.app.search = lambda query, in_=None, comparison=None, exclude_subgroups=False: [
            r for r in (*docs, secret) if r.unread
        ]

        # Collect all visible UUIDs across 3 pages sorted by addition_date descending (None sorts last).
        collected = []
        offset = 0
        while True:
            page = self.data('dt_search_records', query='kind:pdf item:unread', sort='addition_date',
                             fields=['uuid', 'name'], offset=offset, limit=2)
            self.assertEqual(page['total_visible'], 6)
            collected.extend(item['uuid'] for item in page['items'])
            if not page['has_more']:
                break
            offset += 2
        self.assertEqual(collected, ['inv-5', 'inv-4', 'inv-3', 'inv-1', 'inv-0', 'inv-2'])

        # Read bodies with max_text_chars truncation so large batches stay bounded.
        read_out = self.data('dt_read_records', uuids=['inv-5', 'inv-4'], fields=['name', 'plain_text'], max_text_chars=24)
        by_id = {row['uuid']: row for row in read_out['items']}
        self.assertEqual(by_id['inv-5']['text_truncated'], False)
        self.assertEqual(by_id['inv-4']['text_truncated'], True)
        self.assertEqual(len(by_id['inv-4']['plain_text']), 24)

        # Ensure destination group path exists, then resolve it via dt_lookup_records by=location and by=name.
        folder = self.app.record('invoices-2026', parent=self.app.db.root, record_type='group')
        folder.name = 'Invoices'
        folder.location = '/Finance/2026'
        self.app.paths['/Finance/2026/Invoices'] = folder

        by_loc = self.data('dt_lookup_records', by='location', value='/Finance/2026/Invoices', fields=['uuid', 'name'])
        self.assertEqual([r['uuid'] for r in by_loc['items']], ['invoices-2026'])
        by_name = self.data('dt_lookup_records', by='name', value='Invoices', fields=['uuid', 'record_type'])
        self.assertEqual(by_name['items'], [{'uuid': 'invoices-2026', 'record_type': 'group'}])

        moves = self.data('dt_move_records', uuids=collected, destination_group_uuid=folder.uuid)
        moved_ids = [r['destination_uuid'] for r in moves['succeeded'] if r['destination_uuid']]
        self.assertEqual(moved_ids, collected)
        tags = self.data('dt_set_tags', uuids=moved_ids, mode='add', tags=['filed-2026'])
        receipt = self.data('dt_update_records', uuids=[r['uuid'] for r in tags['succeeded']], changes={'unread': False})
        self.assertEqual(len(receipt['succeeded']), 6)
        self.assertEqual(receipt['failed'], [])
        for rec in docs:
            self.assertFalse(rec.unread)
            self.assertEqual(rec.tags, ['inbox', 'filed-2026'])
            self.assertEqual(rec.parents, [folder])
        self.assertTrue(secret.unread)
        self.assertEqual(secret.tags, [])

    def test_text_ranges_use_code_points_per_field_and_stop_at_eof(self):
        rec = self.app.record('doc', parent=self.app.incoming_group, record_type='markdown')
        rec.plain_text, rec.source, rec.markdown_source = 'a🐑文xyz', 'b🐑', 'c🐑123'
        args = dict(uuids=['doc'], fields=['plain_text', 'source', 'markdown_source'], max_text_chars=3)
        first = self.data('dt_read_records', **args, text_offset=2)['items'][0]
        self.assertEqual((first['plain_text'], first['source'], first['markdown_source']), ('文xy', '', '123'))
        self.assertTrue(first['text_truncated'])
        tail = self.data('dt_read_records', **args, text_offset=first['next_text_offset'])['items'][0]
        self.assertEqual(tail['plain_text'], 'z')
        self.assertIsNone(tail['next_text_offset'])
        self.assertFalse(tail['text_truncated'])
        self.assertEqual(self.tool_error('dt_read_records', **args, text_offset=-1)['code'], 'validation_error')

    def test_cancelled_creation_finishes_rules_and_identical_call_starts_over(self):
        args = {'items': [{'type': 'markdown', 'name': name} for name in ('A', 'B')]}
        with patch.object(self.app, 'create_record_with', wraps=self.app.create_record_with) as create:
            self.assertEqual(self.call('dt_create_record', args, cancelled=lambda: self.app.created > 0),
                             (202, None))
            self.assertEqual(self.app.created, 1)
            self.assertIn(('rule', 'generated-1', 'rv01'), self.app.log)
            self.data('dt_create_record', **args)
            self.assertEqual([call.args[0]['name'] for call in create.call_args_list], ['A', 'A', 'B'])
        self.assertEqual([row[1] for row in self.app.log if row[0] == 'rule'],
                         ['generated-1', 'generated-2', 'generated-3'])

    def test_cancelled_update_only_runs_hooks_for_committed_changes(self):
        a, b = [self.app.record(name, parent=self.app.incoming_group) for name in ('a', 'b')]
        args = {'uuids': ['a', 'b'], 'changes': {'rating': 4}}
        self.assertEqual(self.call('dt_update_records', args, cancelled=lambda: a.rating == 4), (202, None))
        self.assertEqual((a.rating, b.rating), (4, 0))
        self.assertEqual([row for row in self.app.log if row[0] == 'rule'], [('rule', 'a', 'rv15')])

    def test_lost_success_response_does_not_bypass_new_exclusion(self):
        rec = self.app.record('doc', parent=self.app.incoming_group)
        with patch.object(self.app, 'refresh_record', create=True, return_value=True) as refresh:
            self.assertEqual(self.call('dt_refresh_record', {'uuid': rec.uuid}, cancelled=lambda: refresh.called),
                             (202, None))
            rec.exclude_from_chat = True
            error = self.tool_error('dt_refresh_record', uuid=rec.uuid)
            self.assertEqual(error['code'], 'privacy_excluded')
            refresh.assert_called_once()

    def test_cancelled_summary_is_not_replayed(self):
        src = self.app.record('paper', parent=self.app.incoming_group)
        summaries = []

        def summarize_contents(*, records, to, in_, as_=None):
            out = self.app.record(f'summary-{len(summaries)}', parent=in_, record_type='markdown')
            out.plain_text = records[0].plain_text
            summaries.append(out)
            return out

        self.app.summarize_contents = summarize_contents
        args = {'uuids': [src.uuid]}
        self.assertEqual(self.call('dt_ai_summarize', args, cancelled=lambda: bool(summaries)), (202, None))
        summaries[0].exclude_from_chat = True
        src.plain_text = 'Revised'
        fresh = self.data('dt_ai_summarize', **args)
        self.assertEqual(fresh['summary_record']['uuid'], 'summary-1')
        self.assertEqual(fresh['plain_text'], 'Revised')

    def test_chat_skills_inventory_skill_not_found_blocking_db_details_and_sep1303_errors(self):
        """Verify chat_skills inventory, distinct skill -1728 error, blocking DB diagnostic, and SEP-1303 validation."""
        with tempfile.TemporaryDirectory() as tmp:
            chat_dir = Path(tmp) / 'Chat'
            chat_dir.mkdir()
            (chat_dir / 'Skills.plist').write_bytes(plistlib.dumps({
                'version': 1,
                'skills': [
                    {'name': 'Translate', 'keyword': '/tr', 'summary': 'Translate selection', 'kind': 'skill',
                     'enabled': True, 'confirm': False, 'scope': 'selected-text', 'tools': 'none',
                     'instructions': 'SECRET SYSTEM PROMPT'},
                    {'name': 'Purge Vault', 'keyword': '/purge', 'summary': 'Destructive cleanup', 'kind': 'skill',
                     'enabled': True, 'confirm': True, 'scope': 'inherit', 'tools': 'organize',
                     'instructions': 'ANOTHER SECRET'},
                    {'name': 'Draft Old', 'enabled': False, 'confirm': False},
                ],
            }))
            self.app._support_root = lambda d: Path(d)
            self.app.chat_skills = lambda *, include_disabled=False: DEVONthink.chat_skills(
                self.app, include_disabled=include_disabled, support_dir=Path(tmp),
            )
            self.app.imprinter_configuration_names = lambda: []

            listed = self.data('dt_list_automation', kinds=['chat_skills'])
            self.assertEqual(listed['chat_skills'], [
                {'name': 'Translate', 'keyword': '/tr', 'summary': 'Translate selection', 'kind': 'skill',
                 'enabled': True, 'confirm': False, 'scriptable': True, 'scope': 'selected-text', 'tools': 'none'},
                {'name': 'Purge Vault', 'keyword': '/purge', 'summary': 'Destructive cleanup', 'kind': 'skill',
                 'enabled': True, 'confirm': True, 'scriptable': False, 'scope': 'inherit', 'tools': 'organize'},
            ])
            self.assertNotIn('SECRET', json.dumps(listed))
            all_skills = self.data('dt_list_automation', kinds=['chat_skills'], include_disabled=True)['chat_skills']
            self.assertEqual(len(all_skills), 3)

        # Clean open databases: misspelled skill raising -1728 reports skill not found (not hidden record).
        doc = self.app.record('paper-x', parent=self.app.incoming_group)
        summary_out = self.app.record('hl-out', parent=self.app.incoming_group)
        db = self.app.db
        db.contents, db.parents, db.tag_groups, db.smart_groups = (Contents(0) for _ in range(4))
        self.app.perform_chat_skill = lambda **_: (_ for _ in ()).throw(AppleEventObjectNotFoundError(-1728))

        missing_skill = self.tool_error('dt_run_chat_skill', name='TypoSkill', uuids=[doc.uuid])
        self.assertEqual(missing_skill['code'], 'not_found')
        self.assertIn('TypoSkill', missing_skill['message'])
        self.assertNotIn('unavailable or excluded', missing_skill['message'])

        # Missing record UUID still gives generic unavailable/excluded privacy error before calling skill.
        missing_rec = self.tool_error('dt_run_chat_skill', name='Translate', uuids=['no-such-uuid'])
        self.assertEqual(missing_rec['code'], 'not_found')
        self.assertEqual(missing_rec['message'], 'Record is unavailable or excluded')

        # Secondary visible database with an excluded subgroup names that visible database in details,
        # while highlights extraction and external arXiv research remain unblocked.
        archive_db = SimpleNamespace(
            uuid='db-archive', name='Archive Vault', exclude_from_chat=False,
            contents=Contents(0), parents=Contents(1), tag_groups=Contents(0), smart_groups=Contents(0),
        )
        self.app.databases.append(archive_db)
        blocked = self.tool_error('dt_run_chat_skill', name='Translate', uuids=[doc.uuid])
        self.assertEqual(blocked['code'], 'privacy_excluded')
        self.assertEqual(blocked['details'], {'database_uuid': 'db-archive', 'database_name': 'Archive Vault'})

        self.app.summarize_highlights = lambda **_: summary_out
        hl = self.data('dt_summarize_highlights', kind='highlights', uuids=[doc.uuid])
        self.assertTrue(hl['created'])

        self.app.perform_chat_research = lambda query, *, sources, maximum_results: [
            {'DNti': 'Attention Paper', 'pURL': 'https://arxiv.org/abs/1706.03762', 'CHas': 'Abstract'},
        ]
        research = self.data('dt_chat_research', query='attention', sources=['arxiv'])
        self.assertEqual(len(research['hits']), 1)

        # SEP-1303: schema violations come back as self-correctable tool errors, while unknown tool stays -32602.
        too_many_pages = self.tool_error('dt_get_visuals', uuid=doc.uuid, kind='pdf_pages', pages=[1, 2, 3, 4, 5, 6])
        self.assertEqual(too_many_pages['code'], 'validation_error')
        unknown_status, unknown_reply = self.call('dt_nonexistent_tool', {})
        self.assertEqual((unknown_status, unknown_reply['error']['code']), (400, -32602))

    def test_live_bridge_search_sort_and_name_lookup_stay_pipelined(self):
        """Verify live AEBridge paths for dt_search_records(sort=...) and dt_lookup_records(by='name')."""
        app, _, _ = client('dt4')
        bridge = app._bridge
        bridge.sender = None
        ctx = MCPContext(app, include_excluded=True)
        dispatcher = StatelessDispatcher(ctx)

        hits = RecordList(unpack(id_spec('DTcn', i), bridge) for i in (1, 2, 3))
        pall_rows = [
            {'ID  ': 1, 'UUID': 'u-b', 'pnam': 'beta', 'DTty': EnumValue('mkdn'), 'DTtg': ['z']},
            {'ID  ': 2, 'UUID': 'u-a', 'pnam': 'Alpha', 'DTty': EnumValue('mkdn'), 'DTtg': ['a']},
            {'ID  ': 3, 'UUID': 'u-c', 'pnam': 'gamma', 'DTty': EnumValue('mkdn'), 'DTtg': []},
        ]
        with patch.object(app, 'search', return_value=hits), patch.object(bridge, '_send_queued', return_value=pall_rows) as queue:
            _, reply = dispatcher.dispatch(request('tools/call', modern(
                name='dt_search_records',
                arguments={'query': 'kind:markdown', 'sort': 'name', 'fields': ['uuid', 'name']},
            )))
            items = reply['result']['structuredContent']['items']
            self.assertEqual([r['uuid'] for r in items], ['u-a', 'u-b', 'u-c'])
            self.assertEqual(queue.call_count, 1)  # sorted & projected in 1 single pALL wave!

        db = Database(bridge, id_spec('DTkb', 1))
        with (patch.object(MCPContext, 'resolve_optional_database', return_value=db),
              patch.object(bridge, '_send_queued') as queue):
            queue.side_effect = [
                [['u-found-1'], ['u-found-2'], ['u-found-1'], []],  # 4 collections pipelined in 1 wave, deduplicated
                [unpack(id_spec('DTcn', 9), bridge), unpack(id_spec('DTpr', 10), bridge)],
                [{'ID  ': 9, 'UUID': 'u-found-1', 'pnam': 'Exhibit 12'},
                 {'ID  ': 10, 'UUID': 'u-found-2', 'pnam': 'Exhibit 12'}],
            ]
            _, reply = dispatcher.dispatch(request('tools/call', modern(
                name='dt_lookup_records',
                arguments={'by': 'name', 'value': 'Exhibit 12', 'database': 'db', 'fields': ['uuid', 'name']},
            )))
            self.assertEqual(reply['result']['structuredContent']['items'], [
                {'uuid': 'u-found-1', 'name': 'Exhibit 12'},
                {'uuid': 'u-found-2', 'name': 'Exhibit 12'},
            ])
            self.assertEqual(queue.call_count, 3)


if __name__ == '__main__':
    unittest.main()
