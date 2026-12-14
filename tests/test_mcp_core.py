import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from pydt4 import AppleEventObjectNotFoundError, AppleEventTimeoutError, Record, SmartGroup, TagGroup, TerminologyProfile
from pydt4.aevent import AERecord, EnumValue, id_spec, make_apple_event_error, pack, unpack
from pydt4.mcp.context import MCPContext, RecordView
from pydt4.mcp.protocol import StatelessDispatcher
from pydt4.mcp.schema import ToolDomainError
from test_suites_and_properties import client, event_code


class FakeApp:
    def __init__(self, version='dt4'):
        self.terminology = TerminologyProfile(version)
        self.log = []
        self.records = {}
        self.current_database = self.db = SimpleNamespace(uuid='db', name='Documents', exclude_from_chat=False,
                                                          contents=[], parents=[])
        self.databases = [self.db]
        self.db.root = self.record('root', record_type='group')
        self.db.incoming_group = self.incoming_group = self.record('incoming', parent=self.db.root, record_type='group')
        self.db.trash_group = self.record('trash', parent=self.db.root, record_type='group')
        self.db.root.children = [self.incoming_group, self.db.trash_group]
        self.db.smart_groups = []
        self.db.tag_groups = []
        self.rule = lambda rec, event: True
        self.paths = {}
        self.created = 0
        self.label_names = ['One', 'Two']

    def record(self, uuid, *, parent=None, record_type='txt', tag_type='no tag', excluded=False, db=None):
        rec = SimpleNamespace(uuid=uuid, name='Name of ' + uuid, database=db or self.db,
                              exclude_from_chat=excluded, number_of_replicants=0, tag_type=tag_type,
                              parents=[] if parent is None else [parent], record_type=record_type,
                              location='/' if parent is None else '/Incoming', children=[],
                              tags=[], unread=False, state=False, label=0, rating=0, plain_text='body',
                              creation_date=datetime(2026, 1, 1, tzinfo=timezone.utc))
        self.records[uuid] = rec
        if rec.database is self.db:
            collection = self.db.parents if record_type in {'group', 'smart group'} else self.db.contents
            collection.append(rec)
        return rec

    def get_record_with_uuid(self, uuid, in_=None):
        self.log.append(('get', uuid))
        rec = self.records.get(uuid)
        if rec is None or in_ is not None and rec.database is not in_:
            raise AppleEventObjectNotFoundError(-1728)
        return rec

    def dispatch_rule_event(self, rec, event):
        code = self.terminology.resolve_enum('RuleEvent', event).code
        self.log.append(('rule', rec.uuid, code))
        return self.rule(rec, code)

    def move(self, record, to):
        self.log.append(('move', record.uuid, to.uuid))
        record.parents = [to]
        record.database = to.database
        record.location = '/Trash' if to is self.db.trash_group else '/Moved'
        return record

    def create_record_with(self, properties, in_=None):
        self.created += 1
        kind = self.terminology.enum_name('DataType', properties['type'].code)
        rec = self.record(f'generated-{self.created}', parent=in_, record_type=kind)
        self.log.append(('create', rec.uuid, in_.uuid))
        return rec

    def create_markdown(self, url, *, in_, **_):
        return self.create_record_with({'type': EnumValue('mkdn')}, in_=in_)

    def exists_location(self, path, in_=None):
        self.log.append(('exists', path))
        return path in self.paths

    def get_record_at(self, path, in_=None):
        return self.paths[path]

    def create_location(self, path, in_=None):
        return self.create_record_with({'type': EnumValue('DTgr')}, in_=self.db.root)

    def add_reminder(self, properties, *, to):
        self.log.append(('reminder', to.uuid, properties))
        return SimpleNamespace(**properties)

    def custom_metadata_fields(self):
        return [{'name': 'Reference'}]


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.app = FakeApp()
        self.ctx = MCPContext(self.app, auto_smart_rules=True)

    def call(self, name, args, ctx=None):
        dispatcher = StatelessDispatcher(ctx or self.ctx)
        _, reply = dispatcher.dispatch({'jsonrpc': '2.0', 'id': 0, 'method': 'tools/call',
                                        'params': {'name': name, 'arguments': args}})
        if 'result' in reply:
            result = reply['result']
            if result['isError']:
                self.assertNotIn('structuredContent', result)
            else:
                self.assertIn('structuredContent', result)
                self.assertEqual(result['structuredContent'], json.loads(result['content'][0]['text']))
        return reply

    def payload(self, reply):
        result = reply['result']
        data = json.loads(result['content'][0]['text'])
        if 'structuredContent' in result:
            self.assertEqual(result['structuredContent'], data)
        return data

    def test_visibility_requires_false_on_record_database_and_all_ancestors(self):
        group = self.app.record('group', parent=self.app.db.root, record_type='group')
        child = self.app.record('child', parent=group)
        self.assertIs(self.ctx.resolve_record('child'), child)
        for obj in (group, self.app.db, child):
            for value in (True, None, 0):
                with self.subTest(obj=obj.uuid, value=value):
                    obj.exclude_from_chat = value
                    with self.assertRaises(ToolDomainError) as raised:
                        self.ctx.resolve_record(child.uuid)
                    self.assertEqual(raised.exception.code, 'privacy_excluded')
                    self.assertEqual(self.ctx.serialize_post_mutation_record(child.uuid, disclose_input_uuid=False),
                                     RecordView())
                    self.assertIs(MCPContext(self.app, include_excluded=True).resolve_record(child.uuid), child)
            obj.exclude_from_chat = False
        child.parents.append(self.app.record('private-second-parent', record_type='group', excluded=True))
        self.assertEqual(self.ctx.filter_visible_records([child]), [])

    def test_serialize_record_batches_metadata_and_reuses_uuid_for_item_link(self):
        app, events, replies = client('dt4')
        rec = Record(app._bridge, id_spec('DTrc', 12))
        db_spec = id_spec('DTkb', 4)
        date = datetime(2026, 1, 1, tzinfo=timezone.utc)
        ctx = MCPContext(app)
        replies.extend([pack(AERecord(UUID='doc', pnam='Fixture', DTrp=EnumValue('mkdn'),
                                      DTst=True, DTkb=db_spec, DTcr=date)), pack('db')])
        with patch.object(MCPContext, 'assert_visible') as visible:
            dto = ctx.serialize_record(rec, fields=(
                'name', 'item_link', 'record_type', 'flagged', 'database_uuid',
                'CreationDate', 'creation_date', 'item_link',
            ))
            visible.assert_called_once_with(rec)
        self.assertEqual(dto, {'uuid': 'doc', 'name': 'Fixture', 'item_link': 'x-devonthink-item://doc',
                               'record_type': 'markdown', 'flagged': True, 'database_uuid': 'db',
                               'creation_date': date.isoformat()})
        self.assertEqual(RecordView(dto).to_dict()['resource_link'],
                         {'type': 'resource_link', 'uri': dto['item_link'], 'name': 'Fixture'})
        self.assertEqual([event_code(event) for event in events], [('core', 'getd')] * 2)
        for event, target, code in zip(events, (rec._spec, db_spec), ('pALL', 'UUID')):
            spec = event.param('----').coerce('reco')
            self.assertEqual(unpack(spec.keyword('seld')), EnumValue(code))
            self.assertEqual(spec.keyword('from').data, target.data)

        events.clear()
        replies.append(pack('doc'))
        with patch.object(MCPContext, 'assert_visible'):
            ctx.serialize_record(rec, fields=('uuid', 'item_link'))
            with self.assertRaisesRegex(ToolDomainError, 'Unknown record field'):
                ctx.serialize_record(rec, fields=('name', 'unknown'))
        self.assertEqual(len(events), 1)
        self.assertEqual(unpack(events[0].param('----').coerce('reco').keyword('seld')), EnumValue('UUID'))

    def test_destination_rejects_documents_smart_groups_and_trash(self):
        self.assertIs(self.ctx.resolve_destination_group(None, default_to_incoming=True), self.app.incoming_group)
        for uuid, kind, parent in [('leaf', 'txt', self.app.incoming_group),
                                   ('smart', 'smart group', self.app.incoming_group),
                                   ('under-trash', 'group', self.app.db.trash_group)]:
            self.app.record(uuid, record_type=kind, parent=parent)
            with self.subTest(kind=kind), self.assertRaises(ToolDomainError) as raised:
                self.ctx.resolve_destination_group(uuid)
            self.assertEqual(raised.exception.code, 'invalid_target')

    def test_read_redacts_reminder_scripts_and_dt3_skips_markdown(self):
        class Reminder(SimpleNamespace):
            @property
            def alarm_string(self):
                raise AssertionError('must not read executable reminder source')

        record = self.app.record('doc', parent=self.app.incoming_group)
        record.reminder = Reminder(alarm='embedded script', schedule='once', due_date=record.creation_date)
        record.attached_script = '/Users/private/Actions/Hook.scpt'
        fields = ['creation_date', 'reminder', 'attached_script', 'markdown_source', 'has_text_layer', 'isbn']
        self.app.terminology = TerminologyProfile('dt3')
        ctx = MCPContext(self.app)
        result = self.call('dt_read_records', {'uuids': ['doc', 'missing'], 'fields': fields}, ctx)['result']
        data = json.loads(result['content'][0]['text'])
        self.assertEqual(data['failed'][0]['code'], 'not_found')
        self.assertEqual(data['items'], [{
            'uuid': 'doc', 'creation_date': '2026-01-01T00:00:00+00:00', 'markdown_source': None,
            'reminder': {'alarm': 'embedded script', 'schedule': 'once', 'due_date': '2026-01-01T00:00:00+00:00'},
            'has_attached_script': True, 'attached_script': 'Hook.scpt', 'has_text_layer': None, 'isbn': None,
        }])
        self.assertEqual(data['capability_notes'], [f'{key} is unavailable on DEVONthink 3'
                                                   for key in ('markdown_source', 'has_text_layer', 'isbn')])
        self.assertEqual(ctx.privacy_mode, 'dt3_unsupported')
        legacy = self.call('dt_read_records', {'uuids': ['doc'], 'fields': ['CreationDate']}, ctx)
        self.assertTrue(legacy['result']['isError'])
        self.assertEqual(self.payload(legacy)['error']['code'], 'validation_error')

    def test_database_listing_filters_smart_groups_tags_and_databases(self):
        db = self.app.db
        db.smart_groups = [self.app.record('smart-public', record_type='smart group'),
                           self.app.record('smart-hidden', record_type='smart group', excluded=True)]
        db.tag_groups = [self.app.record('tag-public', record_type='group', tag_type='ordinary tag'),
                         self.app.record('tag-hidden', record_type='group', tag_type='ordinary tag', excluded=True)]
        self.app.databases.append(SimpleNamespace(uuid='hidden-db', name='Private', exclude_from_chat=True))
        data = self.payload(self.call('dt_list_databases', {
            'max_depth': 1, 'include_smart_groups': True, 'include_tags': True,
            'include_custom_metadata_fields': True}))
        self.assertEqual(len(data['databases']), 1)
        self.assertEqual([r['uuid'] for r in data['databases'][0]['smart_groups']], ['smart-public'])
        self.assertEqual(data['databases'][0]['tags'], ['Name of tag-public'])
        self.assertEqual(data['custom_metadata_fields'], [{'name': 'Reference'}])
        self.assertNotIn('hidden', json.dumps(data))
        self.assertEqual(data['label_names'], ['One', 'Two'])

        app, seen, _ = client('dt3')
        with patch.object(MCPContext, 'list_database_properties', return_value=[]):
            data = self.payload(self.call('dt_list_databases', {}, MCPContext(app)))
        self.assertIsNone(data['label_names'])
        self.assertEqual(seen, [])

    def test_content_hash_lookup_and_current_group(self):
        rec = self.app.record('doc')
        self.app.lookup_records_with_content_hash = lookup = Mock(return_value=[rec, self.app.record('secret', excluded=True)])
        args = {'by': 'content_hash', 'value': 'sha1', 'database': 'db', 'fields': ['name']}
        result = self.call('dt_lookup_records', args)['result']
        self.assertEqual(json.loads(result['content'][0]['text'])['items'], [{'uuid': 'doc', 'name': rec.name}])
        lookup.assert_called_once_with('sha1', in_=self.app.db)
        self.app.current_group = self.app.incoming_group
        result = self.call('dt_get_selection', {'scope': 'current_group', 'fields': ['name']})['result']
        self.assertEqual(json.loads(result['content'][0]['text'])['items'][0]['uuid'], 'incoming')
        self.app.terminology = TerminologyProfile('dt3')
        result = self.call('dt_lookup_records', args, MCPContext(self.app))['result']
        self.assertEqual(json.loads(result['content'][0]['text'])['error']['code'], 'unsupported_dt3')
        self.assertEqual(lookup.call_count, 1)

    def test_relations_filter_records_deduplicate_links_and_gate_unlinked_wiki_links(self):
        rec = self.app.record('doc', parent=self.app.incoming_group)
        visible = self.app.record('related', record_type='group')
        hidden = self.app.record('secret', excluded=True)
        rec.parents = [visible]
        kinds = ('incoming_references', 'outgoing_references', 'incoming_wiki_references', 'outgoing_wiki_references')
        for kind in (*kinds, 'duplicates'):
            setattr(rec, kind, [visible, hidden])
        rec.unlinked_wiki_links = ['Mention']
        args = {'uuid': 'doc', 'fields': ['name']}
        result = self.call('dt_get_record_relations', args)['result']
        data = json.loads(result['content'][0]['text'])
        for kind in (*kinds, 'parents', 'duplicates'):
            self.assertEqual(data[kind], [{'uuid': 'related', 'name': visible.name}])
        self.assertEqual(data['unlinked_wiki_links'], ['Mention'])
        self.assertEqual(len(result['content']), 1)
        rec.duplicates = EnumValue('msng')
        del rec.unlinked_wiki_links
        self.app.terminology = TerminologyProfile('dt3')
        data = self.payload(self.call('dt_get_record_relations',
                                      dict(args, kinds=['duplicates', 'unlinked_wiki_links']), MCPContext(self.app)))
        self.assertTrue(all(data[kind] == [] for kind in (*kinds, 'parents', 'duplicates', 'unlinked_wiki_links')))
        self.assertEqual(data['capability_notes'], ['unlinked_wiki_links is unavailable on DEVONthink 3'])

    def test_query_paginates_after_filtering_hidden_items(self):
        a = self.app.record('a', parent=self.app.incoming_group)
        b = self.app.record('b', parent=self.app.incoming_group)
        hidden = self.app.record('hidden', excluded=True)

        class Collection:
            def __getitem__(self, key):
                if key != 'uuid':
                    raise AssertionError('only UUIDs should be projected from mutable collection')
                return [hidden.uuid, a.uuid, b.uuid]

        self.app.db.contents = Collection()
        self.app.search = Mock(return_value=[hidden, a, b])
        for tool, params in (('dt_list_records', {}), ('dt_search_records', {'query': 'test', 'comparison': 'no case'})):
            result = self.call(tool, dict(params, offset=1, limit=1, fields=['name']))['result']
            data = json.loads(result['content'][0]['text'])
            self.assertNotIn('resource_links', data)
            self.assertEqual(len(result['content']), 1)
            self.assertEqual(data['items'], [{'uuid': 'b', 'name': 'Name of b'}])
            self.assertEqual(data['total_visible'], 2)
            self.assertFalse(data['has_more'])
        self.app.search.assert_called_once_with('test', in_=None, comparison=EnumValue('noca'), exclude_subgroups=False)
        self.app.content_record = EnumValue('msng')
        empty = self.payload(self.call('dt_get_selection', {'scope': 'active'}))
        self.assertEqual((empty['items'], empty['total_visible']), ([], 0))

    def test_query_enum_errors_use_the_active_profile(self):
        for version, invalid in (('dt3', 'related'), ('dt4', '')):
            self.app.terminology = TerminologyProfile(version)
            result = self.call('dt_search_records', {'query': 'test', 'comparison': invalid},
                               MCPContext(self.app))['result']
            self.assertTrue(result['isError'])
            error = json.loads(result['content'][0]['text'])['error']
            expected = 'fuzzy, no case, no umlauts' + (', related' if version == 'dt4' else '')
            self.assertEqual((error['code'], error['message']),
                             ('validation_error', f'Invalid SearchCompare value; expected one of: {expected}'))

    def test_create_runs_all_rule_hooks_before_projection_and_never_leaks_hidden_uuid(self):
        hidden = self.app.record('hidden-parent', record_type='group', excluded=True)

        def rule(rec, code):
            if rec.uuid == 'generated-2':
                first = self.app.records['generated-1']
                first.parents = [hidden]
                first.name = 'not for disclosure'
            return True

        self.app.rule = rule
        result = self.call('dt_create_record', {'items': [
            {'type': 'txt', 'name': 'First'},
            {'type': 'txt', 'columns': ['Not a sheet']},
            {'type': 'markdown'},
        ]})['result']
        self.assertEqual([row for row in self.app.log if row[0] in ('create', 'rule')], [
            ('create', 'generated-1', 'incoming'), ('create', 'generated-2', 'incoming'),
            ('rule', 'generated-1', 'rv01'), ('rule', 'generated-2', 'rv01'),
        ])
        self.assertEqual(result['structuredContent']['succeeded'],
                         [{'index': 0, 'uuid': None}, {'index': 2, 'uuid': 'generated-2'}])
        self.assertEqual([f['index'] for f in result['structuredContent']['failed']], [1])
        self.assertTrue(result['structuredContent']['partial'])
        for secret in ('generated-1', 'hidden-parent', 'not for disclosure'):
            self.assertNotIn(secret, json.dumps(result))
        self.assertEqual(len(result['content']), 1)
        for unsafe in ('DTac', 'attached_script'):
            response = self.call('dt_create_record', {'items': [{'type': 'txt', unsafe: 'x'}]})
            self.assertTrue(response['result']['isError'])
            self.assertEqual(self.payload(response)['error']['code'], 'validation_error')
        self.assertEqual(self.app.created, 2)

    def test_read_extended_metadata_and_private_references(self):
        app = self.app
        doc = app.record('doc')
        doc.has_text_layer, doc.isbn, doc.markdown_source = True, '0123456789', '# title'
        doc.front_matter = {'status': 'review', 'tags': ['a', EnumValue('msng')]}
        doc.custom_meta_data = {'fields': [EnumValue('msng'), doc.creation_date, Path('/a'), b'utf8', b'\xff', Record(None, None)]}
        doc.meta_data = {'nested': {'edition': EnumValue('test')}}
        doc.annotation = app.record('private-annotation', excluded=True)
        smart = app.record('smart', record_type='smart group')
        smart.search_predicates, smart.exclude_subgroups, smart.highlight_occurrences = 'name:test', True, False
        smart.search_group = app.record('private-group', record_type='group', excluded=True)
        fields = ['search_predicates', 'search_group_uuid', 'exclude_subgroups', 'highlight_occurrences']
        args = {'uuids': ['doc'], 'fields': ['has_text_layer', 'isbn', 'markdown_source', 'front_matter',
                                           'custom_metadata', 'meta_data', 'annotation', *fields]}
        result = self.call('dt_read_records', args)['result']
        item, = json.loads(result['content'][0]['text'])['items']
        self.assertEqual(item, {'uuid': 'doc', 'has_text_layer': True, 'isbn': '0123456789', 'markdown_source': '# title',
                                'front_matter': {'status': 'review', 'tags': ['a', None]},
                                'custom_metadata': {'fields': [None, doc.creation_date.isoformat(), '/a', 'utf8', '<1 bytes>', None]},
                                'meta_data': {'nested': {'edition': 'test'}}, 'annotation': None,
                                **dict.fromkeys(fields)})
        result = self.call('dt_read_records', {'uuids': ['smart'], 'fields': fields})['result']
        self.assertEqual(json.loads(result['content'][0]['text'])['items'], [
            {'uuid': 'smart', 'search_predicates': 'name:test', 'search_group_uuid': None,
             'exclude_subgroups': True, 'highlight_occurrences': False}])
        doc.annotation.exclude_from_chat = False
        smart.search_group.exclude_from_chat = False
        result = self.call('dt_read_records', {'uuids': ['doc'], 'fields': ['annotation']})['result']
        self.assertEqual(json.loads(result['content'][0]['text'])['items'][0]['annotation'], {
            'uuid': 'private-annotation', 'name': doc.annotation.name, 'record_type': 'txt',
            'item_link': 'x-devonthink-item://private-annotation', 'plain_text': 'body'})
        result = self.call('dt_read_records', {'uuids': ['smart'], 'fields': ['search_group_uuid']})['result']
        self.assertEqual(json.loads(result['content'][0]['text'])['items'][0]['search_group_uuid'], 'private-group')

    def test_front_matter_update_and_define_custom_metadata(self):
        app = self.app
        md = app.record('md', record_type='markdown', parent=app.incoming_group)
        txt = app.record('txt', record_type='txt', parent=app.incoming_group)
        app.update_front_matter = Mock(return_value=True)
        app.define_custom_metadata = Mock(return_value={
            'MDid': 'workflowstage', 'DNti': 'Workflow Stage', 'MDty': 'set',
            'MDfm': EnumValue('msng'), 'MDcu': EnumValue('msng'), 'MDvl': ['Intake', 'Done'],
        })
        res = self.call('dt_set_front_matter', {
            'uuids': ['txt', 'md'], 'values': {'status': 'done'},
        })['result']['structuredContent']
        self.assertEqual([item['uuid'] for item in res['succeeded']], ['md'])
        self.assertEqual([(f['uuid'], f['code']) for f in res['failed']], [('txt', 'invalid_target')])
        self.assertNotEqual(txt.name, 'Updated')  # Rejected before scalar write
        app.update_front_matter.assert_called_once_with(record=md, values={'status': 'done'})

        defined = self.call('dt_define_custom_metadata', {
            'identifier': 'workflowstage', 'value_type': 'set',
            'title': 'Workflow Stage', 'values': ['Intake', 'Done'],
        })['result']['structuredContent']
        self.assertEqual(defined, {'definition': {
            'identifier': 'workflowstage', 'title': 'Workflow Stage', 'value_type': 'set',
            'format': None, 'currency': None, 'values': ['Intake', 'Done'],
        }})
        app.define_custom_metadata.assert_called_once_with(
            'workflowstage', as_='set', title='Workflow Stage',
            values=['Intake', 'Done'], format=None, currency=None)
        app.define_custom_metadata.side_effect = make_apple_event_error(-4)
        err = json.loads(self.call('dt_define_custom_metadata', {'identifier': 'x'})['result']['content'][0]['text'])['error']
        self.assertEqual(err['code'], 'edition_not_supported')
        app.terminology = TerminologyProfile('dt3')
        err_dt3 = json.loads(self.call('dt_define_custom_metadata', {'identifier': 'x'}, MCPContext(app))['result']['content'][0]['text'])['error']
        self.assertEqual(err_dt3['code'], 'unsupported_dt3')

    def test_import_attachments_and_pdf_capture_emit_created_receipts(self):
        app = self.app
        doc = app.record('doc', parent=app.incoming_group)
        attachment = app.record('attachment', parent=app.incoming_group)
        app.import_attachments = Mock(side_effect=[[], [attachment]])
        for expected in ([], ['attachment']):
            result = self.call('dt_import_attachments', {'uuid': 'doc'})['result']['structuredContent']
            self.assertEqual([item['uuid'] for item in result['succeeded']], expected)
            self.assertEqual(result['failed'], [])
        app.import_attachments.assert_called_with(record=doc, to=app.incoming_group)
        self.assertIn(('rule', 'attachment', 'rv02'), app.log)
        app.terminology = TerminologyProfile('dt3')
        result = self.call('dt_import_attachments', {'uuid': 'doc'}, MCPContext(app))['result']
        self.assertEqual(json.loads(result['content'][0]['text'])['error']['code'], 'unsupported_dt3')
        self.assertEqual(app.import_attachments.call_count, 2)

        app.terminology = TerminologyProfile('dt4')
        app.create_pdf_document = Mock(return_value=attachment)
        args = {'url': 'https://example.org/article', 'format': 'pdf', 'width': 1024, 'paginated': True}
        result = self.call('dt_capture_url', args)['result']['structuredContent']
        self.assertEqual(result['format'], 'pdf')
        self.assertEqual(result['record_view']['record']['uuid'], 'attachment')
        app.create_pdf_document.assert_called_once_with(args['url'], in_=app.incoming_group, width=1024,
                                                         paginated=True, readability=None, name=None)
        self.assertIn(('rule', 'attachment', 'rv03'), app.log)
        outcome = self.call('dt_capture_url', dict(args, format='markdown'))['result']
        self.assertEqual(json.loads(outcome['content'][0]['text'])['error']['code'], 'validation_error')

    def test_export_blocks_excluded_descendants_even_in_operator_override(self):
        app = self.app
        group = app.record('export-group', parent=app.db.root, record_type='group')
        hidden = app.record('hidden', parent=group, excluded=True)
        group.children = [hidden]
        doc = app.record('visible-doc', parent=app.incoming_group)
        app.export = Mock(return_value='/exports/doc.txt')
        with tempfile.TemporaryDirectory() as destination_dir:
            result = self.call('dt_export_records', {'uuids': [group.uuid, doc.uuid, doc.uuid],
                                                     'destination_dir': destination_dir},
                               MCPContext(app, include_excluded=True))['result']['structuredContent']
        self.assertEqual(result['succeeded'], [{'uuid': doc.uuid, 'exported_path': '/exports/doc.txt'}])
        self.assertEqual([(f['uuid'], f['code']) for f in result['failed']], [(group.uuid, 'privacy_excluded')])
        self.assertTrue(result['partial'])
        app.export.assert_called_once_with(record=doc, to=destination_dir)

    def test_create_sheet_accepts_cells_and_columns_only_for_sheet_types(self):
        date = '2026-01-02T00:00:00Z'
        props = {'type': 'sheet', 'columns': ['Name', 'Count'], 'cells': [['Fixture', '1'], ['Empty', '']],
                 'creation_date': date, 'modification_date': date}
        with patch.object(self.app, 'create_record_with', wraps=self.app.create_record_with) as create:
            data = self.call('dt_create_record', {'items': [props]})['result']['structuredContent']
            self.assertEqual(data['failed'], [])
            self.assertEqual(self.app.records[data['succeeded'][0]['uuid']].record_type, 'sheet')
            expected_date = datetime(2026, 1, 2, tzinfo=timezone.utc)
            create.assert_called_once_with(dict(props, type=EnumValue('tabl'), creation_date=expected_date,
                                                modification_date=expected_date), in_=self.app.incoming_group)

            items = [{'type': 'txt', key: props[key]}
                     for key in ('columns', 'cells')]
            data = self.call('dt_create_record', {'items': items})['result']['structuredContent']
            self.assertEqual(data['succeeded'], [])
            self.assertEqual([item['code'] for item in data['failed']], ['validation_error'] * 2)
            self.assertEqual(create.call_count, 1)

    def test_dt4_unsupported_import_type_returns_the_sdk_message(self):
        sdk, seen, _ = client('dt4')
        self.app.import_path = sdk.import_path
        with tempfile.NamedTemporaryFile(suffix='.txt') as file:
            result = self.call('dt_import_file', {'path': file.name, 'type': 'txt'})['result']
        error = json.loads(result['content'][0]['text'])['error']
        self.assertEqual((error['code'], error['message']),
                         ('validation_error', "dt4: importCmd argument 'type' is not supported"))
        self.assertEqual(seen, [])

    def test_create_location_authorizes_ancestors_and_only_dispatches_on_new_leaf(self):
        parent = self.app.record('existing', record_type='group')
        self.app.paths = {'/Existing': parent}
        request = {'location': '/Existing'}
        existing = self.call('dt_create_group_path', request)['result']['structuredContent']
        self.assertFalse(existing['created'])
        self.assertEqual(existing['automation']['attempted_calls'], 0)
        self.assertEqual(self.app.created, 0)
        parent.exclude_from_chat = True
        request['location'] += '/New'
        denied = self.call('dt_create_group_path', request)['result']
        self.assertEqual(json.loads(denied['content'][0]['text'])['error']['code'], 'privacy_excluded')
        self.assertEqual(self.app.created, 0)
        parent.exclude_from_chat = False
        self.assertTrue(self.call('dt_create_group_path', request)['result']['structuredContent']['created'])
        self.assertIn(('exists', '/Existing/New'), self.app.log)
        self.assertIn(('rule', 'generated-1', 'rv01'), self.app.log)

    def test_move_keeps_input_identity_but_not_a_new_uuid_hidden_by_rules(self):
        self.app.record('source', parent=self.app.incoming_group)
        self.app.record('dest', record_type='group')
        self.app.move = Mock(return_value=self.app.record('new-id'))
        self.app.rule = lambda rec, event: setattr(rec, 'exclude_from_chat', True)
        reply = self.call('dt_move_records', dict(uuids=['source', 'source'], destination_group_uuid='dest'))
        self.app.move.assert_called_once()
        self.assertIn(('rule', 'new-id', 'rv0A'), self.app.log)
        self.assertEqual(self.payload(reply)['succeeded'], [{'uuid': 'source', 'destination_uuid': None}])
        self.assertNotIn('new-id', json.dumps(reply))

    def test_update_hooks_use_the_returned_move_uuid_and_reminder_checks_resolved_codes(self):
        rec = self.app.record('doc', parent=self.app.incoming_group)
        destination = self.app.record('dest', record_type='group')

        def move(record, to):
            self.assertIs(record, rec)
            self.assertIs(to, destination)
            return self.app.record('moved-copy', parent=destination)

        self.app.move = move
        args = {'uuids': ['doc'], 'reminder': {
            'due_date': '2026-11-25T01:00:00Z', 'schedule': 'once', 'alarm': 'ExternalScript',
        }}
        result = self.call('dt_set_reminder', args)['result']
        self.assertEqual(json.loads(result['content'][0]['text'])['error']['code'], 'validation_error')
        self.assertEqual(self.app.log, [])
        args['reminder']['alarm'] = 'notification'
        self.assertFalse(self.call('dt_set_reminder', args)['result']['isError'])
        data = self.call('dt_move_records', {'uuids': ['doc'], 'destination_group_uuid': 'dest'})['result']['structuredContent']
        self.assertEqual(data['succeeded'], [{'uuid': 'doc', 'destination_uuid': 'moved-copy'}])
        self.assertIn(('rule', 'moved-copy', 'rv0A'), self.app.log)
        reminder = next(row[2] for row in self.app.log if row[0] == 'reminder')
        self.assertEqual(reminder['alarm'].code, 'ra05')
        self.assertEqual(reminder['due_date'], datetime(2026, 11, 25, 1, tzinfo=timezone.utc))
        self.app.terminology = TerminologyProfile('dt3')
        ctx = MCPContext(self.app)
        for tool, payload in [('dt_set_reminder', args), ('dt_update_content', {
                'uuids': ['doc'], 'text': 'a', 'mode': 'replacing'})]:
            result = self.call(tool, payload, ctx)['result']
            self.assertEqual(json.loads(result['content'][0]['text'])['error']['code'], 'unsupported_dt3')
        cleared = []
        rec.clear_reminder = lambda: cleared.append(True)
        self.call('dt_set_reminder', {'uuids': ['doc'], 'reminder': None}, ctx)
        self.assertEqual(cleared, [True])

    def test_update_rejects_references_and_reminder_conflicts_before_scalar_writes(self):
        app = self.app
        doc = app.record('doc', parent=app.incoming_group)
        smart = app.record('smart', record_type='smart group', parent=app.incoming_group)
        other_db = SimpleNamespace(uuid='other-db', exclude_from_chat=False)
        other_db.trash_group = app.record('other-trash', db=other_db, record_type='group')
        app.record('other-group', db=other_db, record_type='group')
        app.record('unrelated', record_type='group')
        app.record('private-annotation', excluded=True)
        for rec, changes, code in (
            (doc, {'search_predicates': 'name:test'}, 'invalid_target'),
            (smart, {'search_group_uuid': 'other-group'}, 'invalid_target'),
            (doc, {'annotation': 'private-annotation'}, 'privacy_excluded'),
        ):
            with self.subTest(changes=changes):
                original = rec.name
                result = self.call('dt_update_records', {'uuids': [rec.uuid], 'changes': dict(changes, name='Bad')})['result']
                self.assertEqual(result['structuredContent']['failed'][0]['code'], code)
                self.assertEqual(rec.name, original)
        for changes in ({'move_from': 'incoming'}, {'clear_reminder': True, 'reminder': {
            'schedule': 'once', 'due_date': '2026-11-25T01:00:00Z',
        }}):
            result = self.call('dt_update_records', {'uuids': [doc.uuid], 'changes': dict(changes, name='Bad')})['result']
            self.assertEqual(json.loads(result['content'][0]['text'])['error']['code'], 'validation_error')
        self.assertEqual(doc.name, 'Name of doc')
        dest = app.record('destination', record_type='group')
        app.move = Mock(return_value=doc)
        args = dict(uuids=[doc.uuid], destination_group_uuid=dest.uuid, from_group_uuid='unrelated')
        bad = self.call('dt_move_records', args)['result']['structuredContent']
        self.assertEqual(bad['failed'][0]['code'], 'invalid_target')
        app.move.assert_not_called()
        args['from_group_uuid'] = 'incoming'
        result = self.call('dt_move_records', args)['result']
        self.assertEqual(result['structuredContent']['failed'], [])
        app.move.assert_called_once_with(record=doc, to=dest, from_=app.incoming_group)

    def test_native_group_subclasses_round_trip_flat_read_and_update(self):
        for (version, type_key), smart_class in product((('dt3', 'DTty'), ('dt4', 'DTrp')), ('DTsg', 'DTsx')):
            with self.subTest(version=version, smart_class=smart_class):
                app, _, replies = client(version)
                sdk_sender = app._bridge.sender
                db = id_spec('DTkb', 1)
                specs = {'smart': id_spec(smart_class, 42, db), 'tag': id_spec('DTta', 43, db)}
                uuid_by_id = {42: 'smart', 43: 'tag'}
                rows = {uuid: AERecord({'ID  ': i, 'UUID': uuid, type_key: EnumValue(kind), 'pnam': uuid,
                                       'DTkb': db, 'DTlo': '/', 'tags': [], 'DTur': False, 'DTst': False,
                                       'DTla': 0, 'DTrt': 0, 'DTcr': None})
                        for i, uuid, kind in [(42, 'smart', 'DTsg'), (43, 'tag', 'DTgr')]}
                rows['smart']['DTqt'] = 'name:old'
                rows['tag']['DTtt'] = EnumValue('gtag')
                writes = []

                def sender(event, timeout):
                    direct = event.param('----')
                    code = event_code(event)
                    if code == ('DTpa', 'cd86'):
                        value = specs[unpack(direct)]
                    else:
                        key = unpack(direct.param('seld')).code
                        owner = direct.param('from')
                        if key == 'ID  ':
                            self.assertEqual(unpack(owner.param('want')), EnumValue('DTkb'))
                            value = [1]
                        elif unpack(owner.param('form')) == EnumValue('test'):
                            self.assertEqual(code, ('core', 'getd'))
                            self.assertEqual(key, 'pALL')
                            value = []  # Neither group belongs to contents or parents in this fixture.
                        else:
                            uuid = uuid_by_id[unpack(owner.param('seld'))]
                            self.assertEqual(owner.data, specs[uuid].data)
                            row = rows[uuid]
                            if code == ('core', 'setd'):
                                row[key] = unpack(event.param('data'))
                                writes.append((uuid, key, row[key]))
                            value = row if key == 'pALL' else row[key]
                    replies.append(pack(value))
                    return sdk_sender(event, timeout)

                app._bridge.sender = sender
                self.assertIsInstance(app.get_record_with_uuid('smart'), SmartGroup)
                self.assertIsInstance(app.get_record_with_uuid('tag'), TagGroup)
                ctx = MCPContext(app, auto_smart_rules=False, include_excluded=True)
                args = {'uuids': ['smart', 'tag'], 'fields': ['record_type', 'search_predicates']}
                result = self.call('dt_read_records', args, ctx)['result']
                self.assertFalse(result['isError'], result)
                result = json.loads(result['content'][0]['text'])
                self.assertEqual(result['failed'], [])
                self.assertEqual(result['items'], [
                    {'uuid': 'smart', 'record_type': 'smart group', 'search_predicates': 'name:old'},
                    {'uuid': 'tag', 'record_type': 'group', 'search_predicates': None},
                ])
                for uuid, kind, changes in (
                    ('smart', 'smart group', {'name': 'Updated search', 'search_predicates': 'name:new'}),
                    ('tag', 'group', {'name': 'Updated tag', 'flagged': True}),
                ):
                    result = self.call('dt_update_records', {'uuids': [uuid], 'changes': changes},
                                       ctx)['result']['structuredContent']
                    self.assertEqual(result['failed'], [])
                    receipt, = result['succeeded']
                    self.assertEqual(receipt['uuid'], uuid)
                    self.assertEqual(rows[uuid]['pnam'], changes['name'])
                    self.assertEqual(rows[uuid]['DTst'], changes.get('flagged', False))
                self.assertEqual(writes, [('smart', 'pnam', 'Updated search'), ('smart', 'DTqt', 'name:new'),
                                          ('tag', 'pnam', 'Updated tag'), ('tag', 'DTst', True)])

    def test_native_group_creation_receipts(self):
        for (version, type_key), smart_class in product((('dt3', 'DTty'), ('dt4', 'DTrp')), ('DTsg', 'DTsx')):
            with self.subTest(version=version, smart_class=smart_class):
                app, seen, replies = client(version)
                sdk_sender = app._bridge.sender
                db = id_spec('DTkb', 1)
                specs = {2: id_spec('DTrc', 2, db), 3: id_spec('DTrc', 3, db),
                         10: id_spec(smart_class, 10, db), 11: id_spec('DTta', 11, db)}
                db_row = AERecord({'ID  ': 1, 'UUID': 'db', 'DTxi': False})
                rows = {i: AERecord({'ID  ': i, 'UUID': uuid, type_key: EnumValue(kind), 'pnam': uuid,
                                     'DTkb': db, 'DTlo': location, 'DTxi': False, 'DTnr': 0, 'tags': [],
                                     'DTur': True, 'DTst': False, 'DTla': 0, 'DTrt': 0, 'DTcr': None})
                        for i, uuid, kind, location in [(2, 'folder', 'DTgr', '/'), (3, 'trash', 'DTgr', '/Trash'),
                                                        (10, 'smart', 'DTsg', '/folder'), (11, 'tag', 'DTgr', '/folder')]}
                rows[11]['DTtt'] = EnumValue('gtag')
                created = []
                receipt_reads = []

                def sender(event, timeout):
                    code = event_code(event)
                    direct = event.param('----')
                    if code == ('DTpa', 'cd86'):
                        self.assertEqual(unpack(direct), 'folder')
                        value = specs[2]
                    elif code == ('DTpa', 'cd08'):
                        self.assertEqual(event.param('DTin').data, specs[2].data)
                        i = {'DTsg': 10, 'DTgr': 11}[unpack(direct.keyword('DTty')).code]
                        rows[i]['pnam'] = unpack(direct.keyword('pnam'))
                        created.append(i)
                        value = specs[i]
                    elif code == ('core', 'cnte'):
                        value = 0
                    else:
                        key = unpack(direct.param('seld')).code
                        owner = direct.param('from')
                        form, selector = (unpack(owner.param(k)) for k in ('form', 'seld'))
                        if key == 'DTtg':
                            value = specs[3]
                        else:
                            self.assertEqual(form, EnumValue('ID  '))
                            row = db_row if selector == 1 else rows[selector]
                            if selector in created and key == 'pALL':
                                self.assertEqual(owner.data, specs[selector].data)
                                receipt_reads.append(selector)
                            value = row if key == 'pALL' else row[key]
                    replies.append(pack(value))
                    return sdk_sender(event, timeout)

                app._bridge.sender = sender
                ctx = MCPContext(app, auto_smart_rules=False)
                create = self.call('dt_create_record', {'destination_group_uuid': 'folder', 'items': [
                    {'type': 'smart group', 'name': 'Smart'}, {'type': 'group', 'name': 'Tag'},
                ]}, ctx)['result']['structuredContent']
                self.assertEqual(create['failed'], [])
                self.assertEqual(create['succeeded'], [{'index': 0, 'uuid': 'smart'}, {'index': 1, 'uuid': 'tag'}])
                self.assertCountEqual(receipt_reads, [10, 11])

    def test_scoped_batch_uses_identity_rows_one_setter_and_no_receipt_reads(self):
        app, seen, replies = client('dt4')
        db = app.databases.by_id(1)
        rows = [AERecord({'ID  ': i, 'UUID': str(i), 'DTkb': db, 'DTxi': False, 'DTnr': 0,
                          'DTrp': EnumValue('mkdn'), 'DTrt': 0}) for i in (4, 2, 3, 5)]
        replies.extend(map(pack, [AERecord({'ID  ': 1, 'UUID': 'db', 'pnam': 'Docs', 'DTxi': False}), rows, 0, 0, None]))
        ids = ['2', '3', '4', '5']
        result = self.call('dt_update_records', dict(database='Docs', uuids=ids, changes={'rating': 4}),
                           MCPContext(app, auto_smart_rules=False))['result']['structuredContent']
        self.assertEqual(result['succeeded'], [{'uuid': u} for u in ids])
        self.assertEqual([event_code(e)[1] for e in seen], ['getd', 'getd', 'cnte', 'cnte', 'setd'])
        predicate = seen[-1].param('----').param('from').param('seld')
        self.assertEqual([unpack(t.param('obj2')) for t in unpack(predicate.param('term'))], [2, 3, 4, 5])

    def test_native_setter_failure_never_replays_or_runs_later_fields(self):
        for code, halted in [(-1712, True), (-10000, False)]:
            with self.subTest(code=code):
                app, seen, replies = client('dt3')
                db = app.databases.by_id(1)
                rows = [AERecord({'ID  ': i, 'UUID': str(i), 'DTkb': db, 'DTty': EnumValue('mkdn'),
                                  'pnam': 'Before', 'DTrt': 0}) for i in (1, 2)]
                replies.extend([db.contents.by_id(i)._spec for i in (1, 2)])
                replies.extend(map(pack, rows))
                sender = app._bridge.sender
                def fail_write(event, timeout):
                    if event_code(event) == ('core', 'setd'):
                        seen.append(event)
                        raise make_apple_event_error(code)
                    return sender(event, timeout)
                app._bridge.sender = fail_write
                data = self.payload(self.call('dt_update_records', dict(uuids=['1', '2'],
                    changes={'name': 'After', 'rating': 4}), MCPContext(app, auto_smart_rules=False)))
                self.assertEqual([event_code(e)[1] for e in seen].count('setd'), 1)
                self.assertEqual(data['succeeded'], [])
                self.assertEqual([f['uuid'] for f in data['failed']], ['1', '2'])
                self.assertEqual(data['halted_on_timeout'], halted)

    def test_native_batch_special_setter_failure_keeps_next_receipt(self):
        app, _, replies = client('dt3')
        send = app._bridge.sender
        db = id_spec('DTkb', 1)
        rows = [AERecord({'ID  ': i, 'UUID': name, 'pnam': name, 'DTkb': db, 'DTty': EnumValue('txt '),
                          'DTlo': '/', 'tags': [], 'DTur': False, 'DTst': False, 'DTla': 0, 'DTrt': 0, 'DTcr': None})
                for i, name in [(10, 'first'), (11, 'next')]]
        setters = []

        def sender(event, timeout):
            code = event_code(event)
            direct = event.param('----')
            if code == ('DTpa', 'cd86'):
                replies.append(id_spec('DTrc', 10 if unpack(direct) == 'first' else 11, db))
                return send(event, timeout)
            if code == ('core', 'setd'):
                prop = direct
                self.assertEqual(unpack(prop.param('seld')), EnumValue('DTcr'))
                target = unpack(prop.param('from').param('seld'))
                setters.append(target)
                if target == 10:
                    raise make_apple_event_error(-1708)
                rows[1]['DTcr'] = unpack(event.param('data'))
                replies.append(pack(None))
                return send(event, timeout)
            key = unpack(direct.param('seld')).code
            owner = direct.param('from')
            self.assertEqual(key, 'pALL')
            who = unpack(owner.param('seld'))
            replies.append(pack(rows[who - 10]))
            return send(event, timeout)

        app._bridge.sender = sender
        creation_date = '2026-01-02T00:00:00+00:00'
        reply = self.call('dt_update_records', {
            'uuids': ['first', 'next'], 'changes': {'creation_date': creation_date},
        }, MCPContext(app, auto_smart_rules=False))
        self.assertEqual(setters, [10, 11], reply)
        self.assertIn('result', reply, reply)
        self.assertFalse(reply['result']['isError'], reply)
        data = reply['result']['structuredContent']
        self.assertEqual([(f['uuid'], f['code']) for f in data['failed']], [('first', 'apple_event_error')])
        self.assertEqual(data['succeeded'], [{'uuid': 'next'}])
        self.assertEqual(rows[1]['DTcr'].isoformat(), creation_date)
        self.assertTrue(data['partial'])
        self.assertFalse(data['halted_on_timeout'])

    def test_dt4_batch_add_and_remove_tags_uses_native_commands_with_fallback(self):
        app, _, replies = client('dt4')
        send = app._bridge.sender
        db = id_spec('DTkb', 1)
        specs = {'a': id_spec('DTrc', 10, db), 'b': id_spec('DTrc', 11, db), 'c': id_spec('DTrc', 12, db)}
        by_id = {10: 'a', 11: 'b', 12: 'c'}
        tags_map = {'a': ['old-a', 'drop'], 'b': ['old-b'], 'c': ['new']}
        commands = []
        reject_native = {'on': False}
        aliases = {'alias': 'old-b'}

        def sender(event, timeout):
            code = event_code(event)
            direct = event.param('----')
            if code == ('DTpa', 'cd86'):
                replies.append(pack(specs[unpack(direct)]))
            elif code == ('core', 'cnte'):
                replies.append(pack(0))
            elif code in {('DTpa', 'cdb8'), ('DTpa', 'cdb9')}:
                if reject_native['on']:
                    raise make_apple_event_error(-1708)
                param = 'DTto' if code[1] == 'cdb8' else 'DTfr'
                targets = [by_id[unpack(s._spec.param('seld'))] for s in unpack(event.param(param), app._bridge)]
                vals = unpack(direct, app._bridge)
                commands.append((code[1], vals, targets))
                for u in targets:
                    cur = tags_map[u]
                    tags_map[u] = ([*cur, *[t for t in vals if t not in cur]] if code[1] == 'cdb8'
                                   else [t for t in cur if t not in [aliases.get(v, v) for v in vals]])
                replies.append(pack(True))
            elif code == ('core', 'setd'):
                u = by_id[unpack(direct.param('from').param('seld'))]
                tags_map[u] = list(unpack(event.param('data'), app._bridge))
                commands.append(('setd', u, tags_map[u]))
                replies.append(pack(None))
            else:
                key = unpack(direct.param('seld')).code
                owner = direct.param('from')
                if unpack(owner.param('want')) == EnumValue('DTkb'):
                    replies.append(pack(AERecord({'ID  ': 1, 'UUID': 'db', 'DTxi': False}) if key == 'pALL' else False))
                else:
                    u = by_id[unpack(owner.param('seld'))]
                    row = AERecord({'ID  ': {'a': 10, 'b': 11, 'c': 12}[u], 'UUID': u, 'pnam': u, 'DTkb': db,
                                    'DTrp': EnumValue('mkdn'), 'DTlo': '/', 'DTxi': False, 'DTnr': 0,
                                    'tags': tags_map[u], 'DTur': False, 'DTst': False, 'DTla': 0, 'DTrt': 0, 'DTcr': None})
                    replies.append(pack(row if key == 'pALL' else row.get(key)))
            return send(event, timeout)

        app._bridge.sender = sender
        ctx = MCPContext(app, auto_smart_rules=False)
        for mode, tags in [('add', ['new']), ('remove', ['drop'])]:
            res = self.call('dt_set_tags', dict(uuids=['a', 'b', 'c'], mode=mode, tags=tags), ctx)['result']['structuredContent']
            self.assertEqual(res['failed'], [])
        self.assertEqual(commands, [('cdb8', ['new'], ['a', 'b', 'c']), ('cdb9', ['drop'], ['a', 'b', 'c'])])
        self.assertEqual(list(tags_map.values()), [['old-a', 'new'], ['old-b', 'new'], ['new']])
        with patch.object(app, 'dispatch_rule_event', return_value=True) as dispatch:
            data = self.payload(self.call('dt_set_tags', dict(uuids=['a', 'b'], mode='remove', tags=['alias']),
                                          MCPContext(app, auto_smart_rules=True)))
            self.assertEqual(data['automation']['attempted_calls'], 1)
            self.assertEqual(dispatch.call_args.args[0]._spec.data, specs['b'].data)
        commands.clear()
        reject_native['on'] = True
        self.call('dt_set_tags', dict(uuids=['a', 'b'], mode='add', tags=['fallback']), ctx)
        self.assertEqual([c[0] for c in commands], ['setd', 'setd'])
        self.assertEqual(tags_map['a'], ['old-a', 'new', 'fallback'])

    def test_partial_metadata_and_property_writes_keep_committed_fields_and_hooks(self):
        rec = self.app.record('a', parent=self.app.incoming_group)
        self.app.add_metadata = Mock(side_effect=[True, False])
        data = self.payload(self.call('dt_set_custom_metadata', dict(uuids=['a'], values={'first': 1, 'second': 2})))
        self.assertTrue(data['partial'])
        self.assertEqual(data['failed'][0]['committed_fields'], ['first'])
        self.assertEqual(data['succeeded'], [])
        class RejectDate(SimpleNamespace):
            @property
            def modification_date(self):
                return None
        self.app.records['a'] = RejectDate(**vars(rec))
        data = self.payload(self.call('dt_update_records', dict(
            uuids=['a'], changes={'rating': 4, 'modification_date': '2026-01-02T00:00:00Z'})))
        self.assertEqual(data['failed'][0]['committed_fields'], ['rating'])
        self.assertTrue(data['partial'])
        self.assertIn(('rule', 'a', 'rv15'), self.app.log)

    def test_automation_deduplicates_caps_skips_dt3_and_halts_on_timeout(self):
        for uuid in ('a', 'b', 'c'):
            self.app.record(uuid)
        with patch('pydt4.mcp.context.MAX_AUTO_RULE_DISPATCHES', 2):
            out = self.ctx.dispatch_after_write([('a', ['rv01', 'creation event']), ('b', ['rv02']), ('c', ['rv03'])])
        self.assertEqual((out.status, out.attempted_calls, out.skipped_over_cap), ('capped', 2, 1))
        self.app.log.clear()

        def timeout(*_):
            raise AppleEventTimeoutError(-1712)

        self.app.rule = timeout
        result = self.call('dt_create_record', {'items': [
            {'type': 'txt'},
            {'type': 'txt'},
        ]})['result']['structuredContent']
        self.assertEqual([v['index'] for v in result['succeeded']], [0, 1])
        self.assertEqual(result['automation']['status'], 'timed_out_unknown')
        self.assertEqual(result['automation']['attempted_calls'], 1)
        self.app.terminology = TerminologyProfile('dt3')
        out = MCPContext(self.app, auto_smart_rules=True).dispatch_after_write([
            ('a', ['rating event', 'rv16', 'commenting event', 'edit externally event'])])
        self.assertEqual(out.skipped_dt3_events, ('rv15', 'rv16', 'rv17', 'rv18'))
        self.assertEqual(out.attempted_calls, 0)
        for env in ({'PYDT4_MCP_DISABLE_SMART_RULES': '1'}, {'PYDT4_MCP_SMART_RULES': 'off'}):
            with patch.dict(os.environ, env, clear=True):
                ctx = MCPContext(self.app)
                self.assertEqual(ctx.dispatch_after_write([('a', ['rv01'])]).status, 'disabled')

    def test_trash_requires_positive_preflight_and_reresolves_before_moving(self):
        app = self.app
        for decision in ('false', 'error', 'hidden', 'missing', 'other_db', 'already_trashed', 'accept'):
            with self.subTest(decision=decision):
                app.log.clear()
                app.record('doc', parent=app.incoming_group)

                def rule(rec, event):
                    self.assertEqual(event, 'rv16')
                    if decision == 'false':
                        return False
                    if decision == 'error':
                        raise AppleEventTimeoutError(-1712)
                    if decision == 'hidden':
                        rec.parents = [app.record('hidden', excluded=True)]
                    if decision == 'missing':
                        del app.records['doc']
                    if decision == 'other_db':
                        rec.parents = []
                        rec.database = SimpleNamespace(uuid='other-db', exclude_from_chat=False)
                    if decision == 'already_trashed':
                        rec.location = '/Trash/Group'
                    return True

                app.rule = rule
                outcome = self.ctx.trash_record_safely('doc')
                mutations = [row for row in app.log if row[0] in ('rule', 'move')]
                self.assertEqual(mutations[:1], [('rule', 'doc', 'rv16')])
                if decision in ('false', 'error'):
                    self.assertEqual(outcome.write, 'aborted_before_trash')
                    self.assertEqual(len(mutations), 1)
                elif decision == 'accept':
                    self.assertEqual(outcome.write, 'committed')
                    self.assertEqual(mutations[1:], [('move', 'doc', 'trash')])
                else:
                    self.assertEqual(outcome.write, 'handled_or_moved_by_rule')
                    self.assertEqual(len(mutations), 1)

    def test_organize_events_follow_the_result_record(self):
        app = self.app
        for uuid in ('a', 'b'):
            app.record(uuid, parent=app.incoming_group)
        app.duplicate = lambda **kwargs: app.record('duplicate-result', parent=kwargs['to'])
        app.replicate = lambda **kwargs: app.record('replicate-result', parent=kwargs['to'])
        app.merge = lambda records, in_: app.record('merge-result', parent=in_)
        for mode, event in [('duplicate', 'rv0F'), ('replicate', 'rv0D')]:
            result = self.call('dt_copy_records', {'mode': mode, 'uuids': ['a'],
                                                   'destination_group_uuid': 'incoming'})['result']
            self.assertIn(('rule', f'{mode}-result', event), app.log)
            self.assertEqual(result['structuredContent']['succeeded'][0]['destination_uuid'], f'{mode}-result')
        result = self.call('dt_merge_records', {'uuids': ['a', 'b'], 'destination_group_uuid': 'incoming'})['result']
        self.assertEqual(result['structuredContent']['succeeded'][0]['uuid'], 'merge-result')
        self.assertIn(('rule', 'merge-result', 'rv01'), app.log)
        response = self.call('dt_trash_records', {'uuids': ['a']})['result']
        self.assertEqual(response['structuredContent']['outcomes'][0]['write'], 'committed')

    def test_organize_pins_sources_and_rechecks_destination_after_each_write(self):
        app, seen, replies = client('dt3')
        sdk_sender = app._bridge.sender
        db_spec = id_spec('DTkb', 7)
        specs = {name: id_spec('DTrc', i, db_spec) for i, name in enumerate(('a', 'b', 'dest', 'copy', 'trash'), 1)}
        names = {spec.data: name for name, spec in specs.items()}
        destination = {'location': '/Receipts'}

        def sender(event, timeout):
            code = event_code(event)
            direct = event.param('----')
            if code == ('DTpa', 'cd86'):
                value = specs.get(unpack(direct))
            elif code == ('core', 'clon'):
                destination['location'] = '/Trash'
                value = specs['copy']
            else:
                prop = unpack(direct.param('seld')).code
                name = names.get(direct.param('from').data)
                if prop == 'DTtg':
                    value = specs['trash']
                elif prop == 'UUID':
                    value = name
                else:
                    value = AERecord(UUID=name, pnam=name, DTkb=db_spec, DTnr=0,
                                     DTlo=destination['location'] if name == 'dest' else '/',
                                     DTty=EnumValue('DTgr' if name == 'dest' else 'mkdn'),
                                     tags=[], DTur=False, DTst=False, DTla=0, DTrt=0, DTcr=None)
            replies.append(pack(value))
            return sdk_sender(event, timeout)

        app._bridge.sender = sender
        result = self.call('dt_copy_records', dict(mode='duplicate', uuids=['a', 'b'], destination_group_uuid='dest'),
                           MCPContext(app, auto_smart_rules=False))['result']
        self.assertFalse(result['isError'], result)
        data = result['structuredContent']
        self.assertEqual([r['destination_uuid'] for r in data['succeeded']], ['copy'])
        self.assertEqual([(f['uuid'], f['code']) for f in data['failed']], [('b', 'invalid_target')])
        self.assertEqual([unpack(e.param('----')) for e in seen if event_code(e) == ('DTpa', 'cd86')],
                         ['a', 'b', 'dest'])
        self.assertEqual([event_code(e) for e in seen].count(('core', 'clon')), 1)

    def test_trash_refuses_unverified_replicants(self):
        app = self.app
        record = app.record('doc', parent=app.incoming_group)
        record.number_of_replicants = 1
        with self.assertRaises(ToolDomainError) as raised:
            self.ctx.trash_record_safely('doc')
        self.assertEqual(raised.exception.code, 'invalid_target')
        self.assertEqual([op for op in app.log if op[0] in ('rule', 'move')], [])
        second = app.record('second-parent', record_type='DTgr', excluded=True)
        record.parents.append(second)
        with self.assertRaises(ToolDomainError) as raised:
            self.ctx.trash_record_safely('doc')
        self.assertEqual(raised.exception.code, 'privacy_excluded')
        second.exclude_from_chat = False
        self.assertEqual(self.ctx.trash_record_safely('doc').write, 'committed')

    def test_project_collection_uses_identity_rows_with_fail_closed_privacy_fallbacks(self):
        def make_bridge_app(version, records_by_uuid, *, contents_uuids, group_children=None,
                            excluded_parent_count=0, excluded_tag_count=0, mismatch_prop=None):
            app, seen, replies = client(version)
            sdk_sender = app._bridge.sender
            db_spec = id_spec('DTkb', 'db1')
            group_children = group_children or {}
            identities = dict(enumerate(records_by_uuid, 1))
            for i, uid in identities.items():
                records_by_uuid[uid]['ae']['ID  '] = i
            get_uuid_calls = []

            def resolve_spec(spec):
                rec = spec.coerce('reco')
                form = unpack(rec.keyword('form')).code
                seld = unpack(rec.keyword('seld'))
                if form == 'ID  ':
                    return identities.get(seld, seld)
                if form == 'indx' and isinstance(seld, int):
                    parent_id = resolve_spec(rec.keyword('from'))
                    want = unpack(rec.keyword('want')).code
                    if want == 'DTpr':
                        return records_by_uuid[parent_id]['parents'][seld - 1]
                return None

            def sender(event, timeout):
                code = event_code(event)
                direct = event.param('----')
                value = None
                if code == ('DTpa', 'cd86'):  # get_record_with_uuid
                    target_uuid = unpack(direct)
                    get_uuid_calls.append(target_uuid)
                    value = id_spec('DTrc', target_uuid) if target_uuid in records_by_uuid else EnumValue('msng')
                elif code == ('core', 'cnte'):
                    obj = direct.coerce('reco')
                    want = unpack(obj.keyword('want')).code
                    form = unpack(obj.keyword('form')).code
                    if form == 'test':
                        value = excluded_parent_count if want == 'DTpr' else excluded_tag_count if want == 'DTta' else 0
                    elif want == 'DTpr':
                        rec_id = resolve_spec(obj.keyword('from'))
                        value = len(records_by_uuid[rec_id]['parents'])
                    else:
                        value = 0
                elif code == ('core', 'getd'):
                    prop = direct.coerce('reco')
                    key = unpack(prop.keyword('seld')).code
                    owner = prop.keyword('from').coerce('reco')
                    if key in {'DTcu', 'DTkb'}:
                        value = db_spec
                    else:
                        form = unpack(owner.keyword('form')).code
                        if form == 'indx' and not isinstance(unpack(owner.keyword('seld')), int):
                            want = unpack(owner.keyword('want')).code
                            if want == 'DTcn':
                                uuids = contents_uuids
                            elif want == 'DTch':
                                uuids = group_children[resolve_spec(owner.keyword('from'))]
                            elif want == 'DTpr':
                                uuids = records_by_uuid[resolve_spec(owner.keyword('from'))]['parents']
                            else:
                                uuids = []
                            if key == 'pALL':
                                value = None if mismatch_prop else [AERecord(**records_by_uuid[u]['ae']) for u in uuids]
                            else:
                                vals = [records_by_uuid[u]['ae'][key] for u in uuids]
                                if mismatch_prop == key:
                                    vals = vals[:-1]
                                value = vals
                        else:
                            who = resolve_spec(owner)
                            if who == 'db1':
                                value = {'UUID': 'db1', 'DTxi': False, 'pnam': 'Bench',
                                         'DTtg': id_spec('DTrc', 'trash')}.get(key)
                            else:
                                meta = records_by_uuid[who]
                                value = AERecord(**meta['ae']) if key == 'pALL' else meta['ae'].get(key)
                replies.append(pack(value))
                return sdk_sender(event, timeout)

            app._bridge.sender = sender
            return app, seen, get_uuid_calls

        def rec_meta(uuid, name, *, excluded=False, replicants=0, tags=(), parents=('grp',),
                     rtype='mkdn', location='/Grp'):
            return {
                'parents': list(parents),
                'ae': {
                    'UUID': uuid, 'pnam': name, 'DTrp': EnumValue(rtype), 'DTty': EnumValue(rtype),
                    'DTxi': excluded, 'DTnr': replicants, 'tags': list(tags), 'DTlo': location,
                    'DTkb': id_spec('DTkb', 'db1'), 'DTst': False, 'DTur': False, 'DTla': 0,
                    'DTrt': 0, 'DTcr': None,
                },
            }

        # Replicants still require ancestor checks; missing exclusion flags fail closed.
        recs = {
            'grp': rec_meta('grp', 'Group', parents=(), rtype='DTgr', location='/'),
            'hidden-grp': rec_meta('hidden-grp', 'Secret', excluded=True, parents=(), rtype='DTgr', location='/'),
            'ok1': rec_meta('ok1', 'First'),
            'ok2': rec_meta('ok2', 'Second'),
            'excl': rec_meta('excl', 'Excluded', excluded=True),
            'badbool': rec_meta('badbool', 'BadBool', excluded=None),
            'rep-vis': rec_meta('rep-vis', 'RepVis', replicants=1, parents=('grp',)),
            'rep-hid': rec_meta('rep-hid', 'RepHid', replicants=1, parents=('grp', 'hidden-grp')),
        }
        app, seen, get_uuid_calls = make_bridge_app(
            'dt4', recs,
            contents_uuids=['ok1', 'excl', 'ok1', 'badbool', 'rep-vis', 'rep-hid', 'ok2'],
        )
        res = self.call('dt_list_records', {
            'fields': ['name', 'record_type', 'database_uuid', 'item_link'],
        }, MCPContext(app))['result']
        self.assertFalse(res['isError'], res)
        data = json.loads(res['content'][0]['text'])
        self.assertEqual([r['uuid'] for r in data['items']], ['ok1', 'rep-vis', 'ok2'])
        self.assertEqual(data['total_visible'], 3)
        self.assertEqual(data['items'][0], {
            'uuid': 'ok1', 'name': 'First', 'record_type': 'markdown',
            'database_uuid': 'db1', 'item_link': 'x-devonthink-item://ok1',
        })
        self.assertEqual(get_uuid_calls, [])

        # Excluded parent/tag paths still hide children.
        recs2 = {
            'grp': rec_meta('grp', 'Group', parents=(), rtype='DTgr', location='/'),
            'trash': rec_meta('trash', 'Trash', parents=(), rtype='DTgr', location='/Trash'),
            'secret-tag': rec_meta('secret-tag', 'SecretTag', excluded=True, parents=(), rtype='DTgr', location='/Tags'),
            'clean': rec_meta('clean', 'Clean', tags=(), parents=('grp',)),
            'tagged-hidden': rec_meta('tagged-hidden', 'TaggedHidden', tags=('SecretTag',), parents=('grp', 'secret-tag')),
            'under-hidden': rec_meta('under-hidden', 'UnderHidden', parents=('secret-tag',)),
        }
        recs2['secret-tag']['ae']['DTtt'] = EnumValue('otag')
        app2, _, calls2 = make_bridge_app(
            'dt4', recs2,
            contents_uuids=['clean', 'under-hidden'],
            group_children={'grp': ['clean', 'tagged-hidden']},
            excluded_tag_count=1,
        )
        res_db = self.call('dt_list_records', {'fields': ['name']}, MCPContext(app2))['result']
        self.assertEqual([r['uuid'] for r in json.loads(res_db['content'][0]['text'])['items']], ['clean'])
        self.assertEqual(calls2, [])

        calls2.clear()
        res_grp = self.call('dt_list_records', {'group_uuid': 'grp', 'fields': ['name']},
                            MCPContext(app2))['result']
        self.assertEqual([r['uuid'] for r in json.loads(res_grp['content'][0]['text'])['items']], ['clean'])
        self.assertEqual(calls2, ['grp'])

        # Missing collection properties fall back to stable UUID resolution.
        app3, _, calls3 = make_bridge_app(
            'dt4', recs,
            contents_uuids=['ok1', 'ok2'],
            mismatch_prop='pnam',
        )
        res3 = self.call('dt_list_records', {'fields': ['name']}, MCPContext(app3))['result']
        self.assertEqual([r['uuid'] for r in json.loads(res3['content'][0]['text'])['items']], ['ok1', 'ok2'])
        self.assertEqual(calls3, ['ok1', 'ok2'])

        # 4) DT3 / include_excluded skips privacy probes and batches cleanly with zero per-item gets.
        app4, _, calls4 = make_bridge_app('dt3', recs, contents_uuids=['ok1', 'ok2'])
        res4 = self.call('dt_list_records', {'fields': ['name', 'record_type']},
                         MCPContext(app4))['result']
        self.assertEqual([r['uuid'] for r in json.loads(res4['content'][0]['text'])['items']], ['ok1', 'ok2'])
        self.assertEqual(calls4, [])

    def test_live_visibility_fast_path_reuses_props_and_falls_back_on_excluded_or_replicant(self):
        app, seen, replies = client('dt4')
        sdk_sender = app._bridge.sender
        db_spec = id_spec('DTkb', 7)
        other_db_spec = id_spec('DTkb', 8)
        excluded_parents = {'count': 0}
        parent_walks: list[int] = []
        pall_calls: list[int] = []

        recs = {
            10: {'UUID': 'grp', 'pnam': 'Group', 'DTxi': False, 'DTnr': 0, 'DTkb': db_spec,
                 'DTrp': EnumValue('DTgr'), 'DTlo': '/', 'parents': []},
            11: {'UUID': 'hidden-grp', 'pnam': 'Secret', 'DTxi': True, 'DTnr': 0, 'DTkb': db_spec,
                 'DTrp': EnumValue('DTgr'), 'DTlo': '/', 'parents': []},
            12: {'UUID': 'cross-grp', 'pnam': 'Cross', 'DTxi': False, 'DTnr': 0, 'DTkb': other_db_spec,
                 'DTrp': EnumValue('DTgr'), 'DTlo': '/', 'parents': []},
            20: {'UUID': 'ok1', 'pnam': 'One', 'DTxi': False, 'DTnr': 0, 'DTkb': db_spec,
                 'DTrp': EnumValue('mkdn'), 'DTlo': '/Group/', 'parents': [10]},
            21: {'UUID': 'ok2', 'pnam': 'Two', 'DTxi': False, 'DTnr': 0, 'DTkb': db_spec,
                 'DTrp': EnumValue('mkdn'), 'DTlo': '/Group/', 'parents': [10]},
            22: {'UUID': 'rep-hidden', 'pnam': 'RepHidden', 'DTxi': False, 'DTnr': 1, 'DTkb': db_spec,
                 'DTrp': EnumValue('mkdn'), 'DTlo': '/Group/', 'parents': [10, 11]},
            23: {'UUID': 'rep-cross', 'pnam': 'RepCross', 'DTxi': False, 'DTnr': 1, 'DTkb': db_spec,
                 'DTrp': EnumValue('mkdn'), 'DTlo': '/Group/', 'parents': [10, 12]},
            24: {'UUID': 'under-hidden', 'pnam': 'UnderHidden', 'DTxi': False, 'DTnr': 0, 'DTkb': db_spec,
                 'DTrp': EnumValue('mkdn'), 'DTlo': '/Secret/', 'parents': [11]},
        }
        by_uuid = {v['UUID']: k for k, v in recs.items()}

        def resolve_id(spec):
            rec_s = spec.coerce('reco')
            form = unpack(rec_s.keyword('form')).code
            seld = unpack(rec_s.keyword('seld'))
            if form == 'ID  ':
                return seld
            if form == 'indx' and isinstance(seld, int) and unpack(rec_s.keyword('want')).code == 'DTpr':
                pid = resolve_id(rec_s.keyword('from'))
                return recs[pid]['parents'][seld - 1]
            return None

        def sender(event, timeout):
            code = event_code(event)
            direct = event.param('----')
            value = None
            if code == ('core', 'cnte'):
                obj = direct.coerce('reco')
                form = unpack(obj.keyword('form')).code
                want = unpack(obj.keyword('want')).code
                if form == 'test':
                    value = excluded_parents['count'] if want == 'DTpr' else 0
                elif want == 'DTpr':
                    rid = resolve_id(obj.keyword('from'))
                    parent_walks.append(rid)
                    value = len(recs[rid]['parents'])
                else:
                    value = 0
            elif code == ('DTpa', 'cd86'):
                uid = unpack(direct)
                value = id_spec('DTrc', by_uuid[uid]) if uid in by_uuid else EnumValue('msng')
            elif code == ('core', 'getd'):
                prop = direct.coerce('reco')
                key = unpack(prop.keyword('seld')).code
                owner = prop.keyword('from').coerce('reco')
                owner_want = unpack(owner.keyword('want')).code
                who = resolve_id(owner)
                if owner_want == 'DTkb':
                    value = False if key == 'DTxi' else (f'db-{who}' if key == 'UUID' else 'DB')
                elif key == 'pALL':
                    pall_calls.append(who)
                    value = AERecord({k: v for k, v in recs[who].items() if k != 'parents'})
                else:
                    value = recs[who].get(key)
            replies.append(pack(value))
            return sdk_sender(event, timeout)

        app._bridge.sender = sender
        ctx = MCPContext(app)

        # Clean DB: filter_visible_records_with_props checks DB once, skips parent walks for ok1/ok2,
        # reuses pALL for serialize_record, and falls back to walk parents for replicants (hiding both).
        batch = [Record(app._bridge, id_spec('DTrc', i)) for i in (20, 21, 22, 23)]
        visible = ctx.filter_visible_records_with_props(batch, fresh=True)
        self.assertEqual([r.properties['uuid'] if p is None else p['uuid'] for r, p in visible], ['ok1', 'ok2'])
        self.assertEqual(parent_walks, [22, 23])
        self.assertEqual(pall_calls.count(20), 1)
        self.assertEqual(pall_calls.count(21), 1)

        # serialize_record with _props emits zero additional Apple Events.
        before = len(seen)
        dto = ctx.serialize_record(visible[0][0], fields=('name', 'record_type'),
                                      _verified=True, _props=visible[0][1])
        self.assertEqual(len(seen), before)
        self.assertEqual(dto, {'uuid': 'ok1', 'name': 'One', 'record_type': 'markdown'})

        # Dirty DB (excluded parent exists): non-replicant record falls back to parent walk and is hidden.
        excluded_parents['count'] = 1
        parent_walks.clear()
        visible_dirty = ctx.filter_visible_records_with_props(
            [Record(app._bridge, id_spec('DTrc', 20)), Record(app._bridge, id_spec('DTrc', 24))],
            fresh=True,
        )
        self.assertEqual([p['uuid'] for _, p in visible_dirty], ['ok1'])
        self.assertEqual(parent_walks, [20, 10, 24])

    def test_query_tag_filter_plain_text_and_range_pagination(self):
        from pydt4.models import Database
        app, seen, replies = client('dt4')
        sdk_sender = app._bridge.sender
        db_spec = id_spec('DTkb', 1)
        items = [
            {'ID  ': i, 'UUID': f'u{i}', 'pnam': f'N{i}', 'DTpl': f'Body {i}', 'DTxi': False, 'DTnr': 0,
             'DTkb': db_spec, 'tags': ['alpha'] if i % 2 == 0 else []}
            for i in range(6)
        ]
        range_calls = []
        body_reads = []
        vanished = set()
        excluded_in_col = {'count': 0}

        def sender(event, timeout):
            code = event_code(event)
            direct = event.param('----')
            value = None
            if code == ('core', 'cnte'):
                obj = direct.coerce('reco')
                form = unpack(obj.keyword('form')).code
                want = unpack(obj.keyword('want')).code
                if form == 'test':
                    value = excluded_in_col['count'] if want == 'DTcn' else 0
                elif want == 'DTcn':
                    value = len(items)
                else:
                    value = 0
            elif code == ('DTpa', 'cd86'):
                uid = unpack(direct)
                self.assertEqual(event.param('DTin').data, db_spec.data)  # Scoped body lookup.
                if uid not in vanished:
                    value = id_spec('DTrc', int(uid[1:]), db_spec)
            elif code == ('core', 'getd'):
                prop = direct.coerce('reco')
                key = unpack(prop.keyword('seld')).code
                owner = prop.keyword('from').coerce('reco')
                form = unpack(owner.keyword('form')).code
                want = unpack(owner.keyword('want')).code
                if key == 'DTpl':
                    body_reads.append(form)
                if want == 'DTkb':
                    value = False if key == 'DTxi' else 'db1' if key == 'UUID' else 'DB'
                elif form == 'ID  ':
                    row = items[unpack(owner.keyword('seld'))]
                    value = AERecord(row) if key == 'pALL' else row[key]
                elif form == 'indx' and type(index := unpack(owner.keyword('seld'))) is int:
                    value = AERecord(items[index - 1]) if key == 'pALL' else items[index - 1][key]
                elif form == 'rang':
                    rng = owner.keyword('seld').coerce('reco')
                    start = unpack(rng.keyword('star').coerce('reco').keyword('seld'))
                    stop = unpack(rng.keyword('stop').coerce('reco').keyword('seld'))
                    range_calls.append((key, start, stop))
                    value = [AERecord(r) for r in items[start - 1:stop]]
                elif form == 'test':
                    value = [AERecord(r) for r in items if 'alpha' in r['tags']]
                else:
                    value = [AERecord(r) for r in items]
            replies.append(pack(value))
            return sdk_sender(event, timeout)

        app._bridge.sender = sender
        ctx = MCPContext(app)
        db = Database(app._bridge, db_spec)

        # Clean collection with total > limit uses server-side range_spec slice.
        page = ctx.project_collection(db.contents, ('name', 'plain_text'), offset=2, limit=2, verified_db=db)
        self.assertEqual(page['total_visible'], 6)
        self.assertTrue(page['has_more'])
        self.assertEqual([(r['uuid'], r['plain_text']) for r in page['items']],
                         [('u2', 'Body 2'), ('u3', 'Body 3')])
        self.assertEqual(range_calls, [('pALL', 3, 4)])

        # Exercise dt_list_records itself. The body phase must use only scoped, pinned IDs.
        args = dict(where={'tag': 'alpha'}, fields=['plain_text', 'name'], offset=1, limit=2)
        body_reads.clear()
        with patch.object(MCPContext, 'resolve_database', return_value=db):
            result = self.call('dt_list_records', args, ctx)['result']
            self.assertFalse(result['isError'], result)
            tagged = json.loads(result['content'][0]['text'])
            self.assertEqual(tagged['total_visible'], 3)
            self.assertFalse(tagged['has_more'])
            self.assertEqual(tagged['items'], [{'uuid': 'u2', 'plain_text': 'Body 2', 'name': 'N2'},
                                               {'uuid': 'u4', 'plain_text': 'Body 4', 'name': 'N4'}])
            self.assertEqual(body_reads, ['ID  ', 'ID  '])

            vanished.add('u2')
            body_reads.clear()
            result = self.call('dt_list_records', args, ctx)['result']
            tagged = json.loads(result['content'][0]['text'])
            self.assertEqual(tagged['total_visible'], 3)  # The authorized page snapshot stays fixed.
            self.assertEqual([r['uuid'] for r in tagged['items']], ['u4'])
            self.assertNotIn('resource_links', tagged)
            self.assertEqual(len(result['content']), 1)
            self.assertEqual(body_reads, ['ID  '])
        vanished.clear()
        body_reads.clear()
        tail = ctx.project_collection(db.contents, ('plain_text',), offset=5, limit=3, verified_db=db)
        self.assertEqual(tail['items'], [{'uuid': 'u5', 'plain_text': 'Body 5'}])
        self.assertEqual(tail['total_visible'], 6)
        self.assertFalse(tail['has_more'])
        self.assertEqual(body_reads, ['ID  '])

        # Excluded item in collection forces fallback away from range_spec.
        range_calls.clear()
        excluded_in_col['count'] = 1
        items[1]['DTxi'] = True
        page_fb = ctx.project_collection(db.contents, ('name',), offset=0, limit=2, verified_db=db)
        self.assertEqual(range_calls, [])
        self.assertEqual(page_fb['total_visible'], 5)
        self.assertEqual([r['uuid'] for r in page_fb['items']], ['u0', 'u2'])
