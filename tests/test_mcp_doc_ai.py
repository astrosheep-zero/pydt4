"""Exercise document tools through the real MCP registry, context and result encoder."""
import base64
import json
import struct
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import create_autospec, patch

from pydt4 import TerminologyProfile
from pydt4.aevent import AEDescriptor, EnumValue, unpack
from pydt4.mcp.context import MCPContext
from pydt4.mcp.protocol import StatelessDispatcher, ToolRegistry
from pydt4.models import DEVONthink
from pydt4.objc import autorelease_pool
from test_mcp_core import FakeApp
from test_mcp_protocol import request


def png(width=3, height=2):
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))

    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress((b'\0' + b'\xff\x19\x01' * width) * height)) + chunk(b'IEND', b''))


def tiff():
    fields = [(256, 4, 1), (257, 4, 1), (258, 3, 8), (259, 3, 1), (262, 3, 1),
              (273, 4, 0), (277, 3, 1), (278, 4, 1), (279, 4, 1)]
    offset = 8 + 2 + 12 * len(fields) + 4
    return (b'II*\0\x08\0\0\0' + struct.pack('<H', len(fields))
            + b''.join(struct.pack('<HHII', tag, kind, 1, offset if tag == 273 else value)
                       for tag, kind, value in fields) + b'\0\0\0\0\x80')


def synthetic_pdf(bookmarks=False):
    outline = b' /Outlines 8 0 R' if bookmarks else b''
    objects = [b'<< /Type /Catalog /Pages 2 0 R' + outline + b' >>', b'<< /Type /Pages /Kids [3 0 R 5 0 R] /Count 2 >>']
    # Same rendered canvas, visibly different content; the second page is rotated.
    for index, (width, height, fill, rotate) in enumerate(((2400, 800, '1 0 0', 0), (800, 2400, '0 0 1', 90))):
        body = f'{fill} rg 0 0 {width} {height} re f\n'.encode()
        if bookmarks and not index:
            body += b'BT /F1 12 Tf 100 100 Td (Paper text) Tj ET\n'
        objects.extend((f'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} {height}] /Rotate {rotate} '
                        f'/Resources << /Font << /F1 7 0 R >> >> /Contents {4 + 2 * index} 0 R >>'.encode(),
                        f'<< /Length {len(body)} >>\nstream\n'.encode() + body + b'endstream'))
    objects.append(b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>')
    if bookmarks:
        objects.extend([b'<< /Type /Outlines /First 9 0 R /Last 9 0 R /Count 2 >>',
                        b'<< /Title (Introduction) /Parent 8 0 R /Dest [3 0 R /Fit] /First 10 0 R /Last 10 0 R /Count 1 >>',
                        b'<< /Title (Figures) /Parent 9 0 R /Dest [5 0 R /Fit] >>'])
    pdf, offsets = bytearray(b'%PDF-1.4\n'), []
    for index, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf += f'{index} 0 obj\n'.encode() + obj + b'\nendobj\n'
    xref = len(pdf)
    pdf += f'xref\n0 {len(objects) + 1}\n0000000000 65535 f \n'.encode()
    pdf += b''.join(f'{offset:010} 00000 n \n'.encode() for offset in offsets)
    pdf += f'trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode()
    return pdf


class Contents:
    def __init__(self, count):
        self.count = count
        self.checked = []

    def whose(self, predicate):
        with autorelease_pool():
            test = predicate.desc.coerce('reco')
            prop = test.keyword('obj1').coerce('reco')
            self.checked.append((unpack(prop.keyword('seld')).code, unpack(test.keyword('obj2'))))
        return self

    def __getitem__(self, key):
        assert key == 'uuid'
        return ['excluded'] * self.count


class DocumentTests(unittest.TestCase):
    def setUp(self):
        self.app = FakeApp()
        self.registry = ToolRegistry()
        self.dispatcher = StatelessDispatcher(MCPContext(self.app, auto_smart_rules=True), self.registry)
        self.src = self.app.record('source', parent=self.app.incoming_group, record_type='PDF document')
        self.dest = self.app.record('destination', parent=self.app.db.root, record_type='group')
        self.hidden = self.app.record('excluded-group', parent=self.app.db.root, record_type='group', excluded=True)
        self.out = self.app.record('fresh-result', parent=self.dest)

    def native(self, method, value=None, *, effect=None):
        mock = create_autospec(getattr(DEVONthink, method).__get__(self.app), return_value=value, side_effect=effect)
        setattr(self.app, method, mock)
        return mock

    def rpc(self, tool, **args):
        return self.dispatcher.dispatch(request('tools/call', {'name': 'dt_' + tool, 'arguments': args}))[1]

    def result(self, tool, **args):
        reply = self.rpc(tool, **args)
        self.assertIn('result', reply, reply)
        result = reply['result']
        if not result['isError']:
            self.assertIn('structuredContent', result)
            self.assertEqual(result['structuredContent'], json.loads(result['content'][0]['text']))
        else:
            self.assertNotIn('structuredContent', result)
        return result

    def data(self, tool, **args):
        result = self.result(tool, **args)
        self.assertFalse(result['isError'], result)
        return json.loads(result['content'][0]['text'])

    def rejected(self, code, tool, **args):
        if isinstance(code, int):
            self.assertEqual(self.rpc(tool, **args)['error']['code'], code)
        else:
            result = self.result(tool, **args)
            self.assertTrue(result['isError'], result)
            self.assertEqual(json.loads(result['content'][0]['text'])['error']['code'], code)

    def images(self, kind, **args):
        result = self.result('get_visuals', kind=kind, uuid=self.src.uuid, **args)
        self.assertFalse(result['isError'], result)
        content = result['content'][1:]
        self.assertTrue(all(item['type'] == 'image' for item in content))
        raw = [base64.b64decode(item['data'], validate=True) for item in content]
        rows = json.loads(result['content'][0]['text'])['items']
        self.assertEqual([(v['mime_type'], v['byte_count']) for v in rows],
                         [(item['mimeType'], len(data)) for item, data in zip(content, raw)])
        return rows, raw

    def rules(self):
        return [row[1:] for row in self.app.log if row[0] == 'rule']

    def test_flat_document_inputs_reject_cross_mode_arguments(self):
        self.rejected('validation_error', 'ocr', uuid='source', file_path='/tmp/unused')
        self.rejected('validation_error', 'compare_records', uuid='source', content='both')
        self.rejected('validation_error', 'resolve_citation', by='book', doi='wrong mode')
        self.rejected('validation_error', 'get_visuals', kind='image', uuid='source', pages=[1])
        self.rejected('validation_error', 'get_visuals', kind='pdf_pages', uuid='source')
        self.rejected('validation_error', 'manage_version', op='save', uuid='source', version_uuid='extra')
        self.assertFalse(self.app.log)

    def test_dictionary_enum_schemas_and_errors_name_accepted_values(self):
        imprint = dict(uuid='source', text='Stamp', font='Helvetica', size=12, position='center')
        cases = (
            ('compare_records', {'content': 'fixture'}, 'comparison', 'data comparison, tags comparison'),
            ('summarize_highlights', {'kind': 'highlights', 'uuids': ['source']}, 'format_type', 'markdown, rich, sheet'),
            ('convert_record', {'uuid': 'source'}, 'convert_type', 'PDF document'),
            ('ocr', {'uuid': 'source'}, 'ocr_type', 'Annotate document, Comment document, PDF document'),
            ('imprint_pdf', imprint, 'position', 'top center, top left, top right'),
            ('imprint_pdf', imprint, 'border_style', 'left arrow, none, oval'),
            ('imprint_pdf', imprint, 'occurrence', 'even pages, every page, first page only'),
        )
        for tool, args, field, names in cases:
            with self.subTest(tool=tool, field=field):
                props = self.registry.get('dt_' + tool).input_schema['properties']
                self.assertIn(names, props[field]['description'])
                result = self.result(tool, **(args | {field: 'invalid-enum-value'}))
                self.assertTrue(result['isError'])
                error = json.loads(result['content'][0]['text'])['error']
                self.assertEqual(error['code'], 'validation_error')
                self.assertIn(names, error['message'])

    def test_visuals_validate_and_pass_through_or_transcode_actual_image_data(self):
        raw = png()
        self.src.thumbnail = raw
        self.assertEqual(self.images('thumbnail')[1], [raw])
        for mime, sample in [('image/gif', 'R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7'),
                             ('image/webp', 'UklGRhwAAABXRUJQVlA4TBAAAAAvAAAAAAfQjP5n/wMR0f8A')]:
            self.src.image = base64.b64decode(sample)
            rows, images = self.images('image')
            self.assertEqual(rows[0]['mime_type'], mime)
            self.assertEqual(images, [self.src.image])
        with autorelease_pool():
            self.src.image = AEDescriptor.raw('****', tiff())
            rows, images = self.images('image')
            self.assertEqual(rows[0]['mime_type'], 'image/png')
            self.assertTrue(images[0].startswith(b'\x89PNG\r\n\x1a\n'))
            for missing in (None, EnumValue('msng'), AEDescriptor.raw('msng', b''), ''):
                self.src.image = missing
                self.assertEqual(self.images('image'), ([], []))
        with tempfile.TemporaryDirectory() as directory:
            image_path = Path(directory) / 'dt3-image.png'
            image_path.write_bytes(raw)
            self.src.image = str(image_path)
            rows, images = self.images('image')
            self.assertEqual((rows[0]['mime_type'], images), ('image/png', [raw]))
            self.rejected('visual_limit', 'get_visuals', kind='image', uuid='source', max_bytes=len(raw) - 1)
            self.src.image = 'relative/image.png'
            self.rejected('invalid_visual', 'get_visuals', kind='image', uuid='source')
        self.rejected('visual_limit', 'get_visuals', kind='thumbnail', uuid='source', max_dimension=2)
        self.rejected('visual_limit', 'get_visuals', kind='thumbnail', uuid='source', max_bytes=len(raw) - 1)
        self.src.thumbnail = b'not an image'
        self.rejected('invalid_visual', 'get_visuals', kind='thumbnail', uuid='source')
        self.src.exclude_from_chat = True
        self.rejected('privacy_excluded', 'get_visuals', kind='thumbnail', uuid='source')
        self.assertTrue(all(op == 'get' for op, *_ in self.app.log))

    def test_pdfkit_bookmarks_and_requested_text_pages(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'fixture.pdf'
            self.src.path = str(path)
            path.write_bytes(synthetic_pdf(bookmarks=True))
            outline = self.data('get_pdf_outline', uuid='source')
            self.assertEqual(outline['page_count'], 2)
            self.assertEqual([(i['title'], i['depth'], i['page']) for i in outline['items']],
                             [('Introduction', 0, 1), ('Figures', 1, 2)])
            result = self.data('read_pdf_pages', uuid='source', pages=[2, 1])
            self.assertEqual([i['page'] for i in result['items']], [2, 1])
            self.assertEqual(result['items'][0]['text'], '')
            self.assertIn('Paper text', result['items'][1]['text'])
            self.assertEqual(result['items'][0]['link'], 'x-devonthink-item://source?page=1')
            self.assertEqual(result['items'][1]['link'], outline['items'][0]['link'])
            self.rejected('validation_error', 'read_pdf_pages', uuid='source', pages=[0])
            self.rejected('invalid_target', 'read_pdf_pages', uuid='source', pages=[3])
            path.write_bytes(synthetic_pdf())
            self.assertEqual(self.data('get_pdf_outline', uuid='source')['items'], [])
            path.write_bytes(b'not pdf')
            self.rejected('invalid_target', 'get_pdf_outline', uuid='source')
            self.src.exclude_from_chat = True
            with patch('subprocess.run') as run:
                self.rejected('privacy_excluded', 'read_pdf_pages', uuid='source', pages=[1])
                run.assert_not_called()

    def test_visuals_render_multiple_real_pdf_pages_in_one_bounded_subprocess(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'raster fixture #1.pdf'
            path.write_bytes(synthetic_pdf())
            self.src.path = str(path)
            self.rejected('validation_error', 'get_visuals', kind='pdf_pages', uuid='source', pages=[1], max_dimension=1601)
            with patch('pydt4.mcp._imaging.subprocess.run', wraps=subprocess.run) as child:
                rows, images = self.images('pdf_pages', pages=[2, 1], max_dimension=1600)
                child.assert_called_once()
                self.assertEqual(child.call_args.kwargs['timeout'], 15)
            self.assertEqual([row['page'] for row in rows], [2, 1])
            for row, raw in zip(rows, images):
                self.assertEqual(row['mime_type'], 'image/png')
                self.assertTrue(raw.startswith(b'\x89PNG\r\n\x1a\n'))
                self.assertLessEqual(max(struct.unpack('>II', raw[16:24])), 1600)
            self.assertNotEqual(*images)
            self.rejected('visual_limit', 'get_visuals', kind='pdf_pages', uuid='source', pages=[2, 1],
                          max_bytes=max(map(len, images)))
            self.rejected('invalid_target', 'get_visuals', kind='pdf_pages', uuid='source', pages=[3])
            for bad in ({'pages': [0]}, {'pages': [1] * 6}):
                self.rejected('validation_error', 'get_visuals', kind='pdf_pages', uuid='source', **bad)
            with patch('pydt4.mcp._imaging.subprocess.run', side_effect=subprocess.TimeoutExpired([], 15)):
                self.rejected('timeout', 'get_visuals', kind='pdf_pages', uuid='source', pages=[1])
        self.assertTrue(all(op == 'get' for op, *_ in self.app.log))

    def test_transcribe_and_mark_use_authorized_record_and_do_not_emit_rules(self):
        transcribe = self.native('transcribe', 'transcript')
        mark = self.native('mark', 2, effect=lambda **_: (self.app.move(self.src, self.hidden), 2)[1])
        self.assertEqual(self.data('transcribe_record', uuid='source', language='',
                                   timestamps=False), {'text': 'transcript'})
        transcribe.assert_called_once_with(record=self.src, language='', timestamps=False)
        marked = self.data('mark_record', uuid='source', terms=['x'], style='underline', comments=['note'])
        self.assertEqual(marked['marked_count'], 2)
        self.assertEqual(marked['record_view']['visibility'], 'unavailable_or_excluded')
        mark.assert_called_once_with(record=self.src, terms=['x'], as_='underline', color=None,
                                     case_insensitive=None, anchored=None, first_occurrence=None,
                                     to=None, destination_page=None, comment=['note'])
        self.src.parents = [self.app.incoming_group]
        link_mark = self.native('mark', 1)
        linked = self.data('mark_record', uuid='source', terms=['ref'], style='link',
                           first_occurrence=True, to_uuid=self.dest.uuid, destination_page=2)
        self.assertEqual(linked['marked_count'], 1)
        link_mark.assert_called_once_with(record=self.src, terms=['ref'], as_='link', color=None,
                                          case_insensitive=None, anchored=None, first_occurrence=True,
                                          to=self.dest, destination_page=2, comment=None)
        self.rejected('privacy_excluded', 'mark_record', uuid='source', terms=['ref'], style='link',
                      to_uuid=self.hidden.uuid)
        self.rejected('privacy_excluded', 'mark_record', uuid='source', terms=['ref'], style='link',
                      to_url=f'x-devonthink-item://{self.hidden.uuid}')
        for bad in (
            {'style': 'link'},
            {'style': 'link', 'to_url': 'https://example.test', 'comment': 'no'},
            {'style': 'link', 'to_uuid': self.dest.uuid, 'to_url': 'https://example.test'},
            {'style': 'highlight', 'destination_page': 0},
        ):
            self.rejected('validation_error', 'mark_record', uuid='source', terms=['ref'], **bad)
        self.src.parents = [self.hidden]
        self.rejected('validation_error', 'mark_record', uuid='source', terms=['x'], comments=[])
        self.rejected('validation_error', 'mark_record', uuid='source', terms=['x'], comments=['note'], comment='both')
        self.rejected('privacy_excluded', 'transcribe_record', uuid='source')
        self.assertFalse(self.rules())

    def test_native_summaries_authorize_destination_and_distinguish_no_result_from_hidden_result(self):
        summarize = self.native('summarize_highlights')
        args = {'uuids': ['source']}
        self.app.incoming_group.exclude_from_chat = True
        self.rejected('privacy_excluded', 'summarize_highlights', kind='highlights', **args)
        summarize.assert_not_called()
        self.app.incoming_group.exclude_from_chat = False
        for missing in (None, EnumValue('msng')):
            summarize.return_value = missing
            actual = self.data('summarize_highlights', kind='highlights', **args)
            self.assertEqual(actual, {'created': False, 'result_visibility': 'not_created',
                                      'summary_record': None, 'plain_text': None})
        summarize.assert_called_with(records=[self.src], to=EnumValue('mkdn'), in_=self.app.db.incoming_group)
        summarize.return_value = self.out
        args['destination_group_uuid'] = self.dest.uuid
        actual = self.data('summarize_highlights', kind='highlights', **args)
        self.assertEqual((actual['result_visibility'], actual['summary_record']['uuid'], actual['plain_text']),
                         ('visible', self.out.uuid, self.out.plain_text))
        # Explicit destination_group_uuid may live in a different visible database.
        other_db = SimpleNamespace(uuid='other', name='Other', exclude_from_chat=False,
                                   trash_group=SimpleNamespace(uuid='other-trash'))
        other_dest = self.app.record('other-dest', record_type='group', db=other_db)
        self.app.databases.append(other_db)
        self.data('summarize_highlights', kind='highlights', uuids=['source'], destination_group_uuid=other_dest.uuid)
        summarize.assert_called_with(records=[self.src], to=EnumValue('mkdn'), in_=other_dest)

        def native_creation(**_):
            self.app.dispatch_rule_event(self.out, 'creation_event')
            self.out.parents = [self.hidden]
            return self.out

        summarize.side_effect = native_creation
        result = self.result('summarize_highlights', kind='highlights', **args)
        self.assertEqual(json.loads(result['content'][0]['text']), {'created': True, 'result_visibility': 'unavailable_or_excluded',
                                                       'summary_record': None, 'plain_text': None})
        self.assertNotIn(self.out.uuid, json.dumps(result))
        self.assertEqual(self.rules(), [(self.out.uuid, 'rv01')])

    def test_mentions_fails_closed_on_database_or_record_exclusion(self):
        mentions = self.native('summarize_mentions')
        db = self.app.db
        db.contents, db.parents, db.tag_groups, db.smart_groups = (Contents(0) for _ in range(4))
        other = SimpleNamespace(exclude_from_chat=True, contents=Contents(1), parents=Contents(0),
                                tag_groups=Contents(0), smart_groups=Contents(0))
        self.app.databases.append(other)
        args = {'uuids': ['source'], 'destination_group_uuid': self.dest.uuid}
        self.rejected('privacy_excluded', 'summarize_highlights', kind='mentions', **args)
        self.assertFalse(self.app.db.contents.checked)
        other.exclude_from_chat = False
        self.rejected('privacy_excluded', 'summarize_highlights', kind='mentions', **args)
        self.assertEqual(other.contents.checked, [('DTxi', True)])
        mentions.assert_not_called()
        other.contents.count = 0
        other.parents.count = 1
        self.rejected('privacy_excluded', 'summarize_highlights', kind='mentions', **args)
        self.assertEqual(other.parents.checked, [('DTxi', True)])
        mentions.assert_not_called()
        other.parents.count = 0
        self.data('summarize_highlights', kind='mentions', **args)
        mentions.assert_called_once_with(records=[self.src], to=EnumValue('mkdn'), in_=self.dest)
        other.exclude_from_chat = True
        self.dispatcher = StatelessDispatcher(MCPContext(self.app, include_excluded=True), self.registry)
        self.data('summarize_highlights', kind='mentions', **args)
        self.assertEqual(mentions.call_count, 2)
        self.assertFalse(self.rules())

    def test_ai_summary_deduplicates_and_authorizes_inputs_before_native_creation(self):
        summarize = self.native('summarize_contents', self.out)
        args = {'uuids': ['source', 'source'], 'summary_style': 'key points summary', 'format_type': 'simple'}
        result = self.data('ai_summarize', **args)
        self.assertTrue(result['created'])
        self.assertEqual(result['summary_record']['uuid'], self.out.uuid)
        self.assertEqual(result['plain_text'], self.out.plain_text)
        summarize.assert_called_once_with(records=[self.src], to='simple', in_=self.app.incoming_group,
                                          as_=EnumValue('SfKy'))
        self.rejected('privacy_excluded', 'ai_summarize', **dict(args, uuids=['source', self.hidden.uuid]))
        self.rejected('validation_error', 'ai_summarize', **dict(args, format_type='sheet'))
        self.assertEqual(summarize.call_count, 1)
        self.assertFalse(self.rules())

    def test_chat_skill_checks_unscoped_privacy_and_refreshes_deleted_pinned_records(self):
        db = self.app.db
        db.contents, db.parents, db.tag_groups, db.smart_groups = Contents(0), Contents(1), Contents(0), Contents(0)

        def execute(**kwargs):
            self.assertEqual(kwargs['record'], [self.src])
            del self.app.records['source']
            del self.src.uuid
            return '終了'

        skill = self.native('perform_chat_skill', effect=execute)
        args = {'name': 'Fixture', 'message': 'inspect', 'engine': 'Ollama', 'model': 'local'}
        self.rejected('privacy_excluded', 'run_chat_skill', **args)
        skill.assert_not_called()
        self.app.db.parents.count = 0
        self.rejected('not_found', 'run_chat_skill', **args, uuids=['source', 'missing'])
        skill.assert_not_called()
        result = self.data('run_chat_skill', **args, uuids=['source', 'source'])
        skill.assert_called_once_with(name='Fixture', message='inspect', engine=EnumValue('OLMA'), model='local',
                                      record=[self.src])
        self.assertEqual(result, {'text': '終了', 'records': [
            {'uuid': 'source', 'visibility': 'unavailable_or_excluded', 'record': None, 'resource_link': None},
        ]})

    def test_dt3_document_gates_precede_native_record_work(self):
        self.app.terminology = TerminologyProfile('dt3')
        for tool, args in (
            ('transcribe_record', {'uuid': 'source'}), ('mark_record', {'uuid': 'source', 'terms': ['x']}),
            ('list_versions', {'uuid': 'source'}), ('manage_version', {'op': 'save', 'uuid': 'source'}),
            ('ai_summarize', {'uuids': ['source']}), ('run_chat_skill', {'name': 'Fixture'}),
            ('search_crossref', {'query': 'x'}), ('resolve_citation', {'by': 'doi', 'doi': '10/x'}),
            ('apply_citation', {'by': 'doi', 'uuid': 'source'}),
            ('download_pdf_from_doi', {'doi': '10/x', 'destination_group_uuid': 'incoming'}),
        ):
            with self.subTest(tool=tool):
                self.rejected('unsupported_dt3', tool, **args)
        self.assertEqual(self.app.log, [])

    def test_compare_and_classify_disclose_only_visible_results(self):
        private = self.app.record('result-behind-private-parent', parent=self.hidden)
        compare = self.native('compare', [private, self.out])
        classify = self.native('classify', [self.dest, self.hidden])
        found = self.result('compare_records', content='text', database='db', comparison='CompareDefault')
        compare.assert_called_once_with(record=None, content='text', to=self.app.db, comparison=EnumValue('ptp0'))
        other_db = SimpleNamespace(uuid='other', name='Other', exclude_from_chat=False)
        self.app.databases.append(other_db)
        self.dest.database = other_db
        self.dest.parents = []
        suggestions = self.result('classify_record', uuid='source', database='other')
        classify.assert_called_once_with(record=self.src, in_=other_db, comparison=None)
        for result, visible in ((found, self.out), (suggestions, self.dest)):
            self.assertFalse(result['isError'], result)
            self.assertEqual([r['uuid'] for r in result['structuredContent']['records']], [visible.uuid])
            self.assertEqual(len(result['content']), 1)
            self.assertNotIn(private.uuid, json.dumps(result))
            self.assertNotIn(self.hidden.uuid, json.dumps(result))
        self.assertFalse(self.rules())

    def test_ocr_file_and_record_emit_only_for_new_results_and_never_for_queued_calls(self):
        ocr = self.native('ocr', self.out)
        with tempfile.NamedTemporaryFile(suffix='.pdf') as file:
            self.src.path = file.name
            self.rejected('privacy_excluded', 'ocr', file_path=file.name,
                          destination_group_uuid=self.hidden.uuid)
            ocr.assert_not_called()
            actual = self.data('ocr', file_path=file.name, ocr_type='pdf', attributes={'title': 'Title'})
            self.assertEqual(actual['record_view']['record']['uuid'], self.out.uuid)
            ocr.assert_called_once_with(file=Path(file.name), attributes={'title': 'Title'}, rotation=None,
                                        to=self.app.incoming_group, type=EnumValue('pdf '), waiting_for_reply=True)
            ocr.return_value = self.src
            self.data('ocr', uuid='source')
            ocr.return_value = self.out
            self.data('ocr', uuid='source')
            queued = self.data('ocr', uuid='source', waiting_for_reply=False)
            self.assertEqual((queued['queued'], queued['record_view'], queued['automation']['status']),
                             (True, None, 'not_applicable'))
            self.assertEqual(self.rules(), [(self.out.uuid, 'rv10')] * 2)
            # Default OCR destination for a record is the source record's database inbox, not current_database.
            other_db = SimpleNamespace(uuid='other', name='Other', exclude_from_chat=False,
                                       trash_group=SimpleNamespace(uuid='other-trash'))
            other_inbox = self.app.record('other-inbox', record_type='group', db=other_db)
            other_db.incoming_group = other_inbox
            other_src = self.app.record('other-src', db=other_db, parent=other_inbox)
            other_src.path = file.name
            self.app.databases.append(other_db)
            self.data('ocr', uuid=other_src.uuid, waiting_for_reply=False)
            self.assertEqual(ocr.call_args.kwargs['to'], other_inbox)

    def test_convert_image_reports_actual_location_and_convert_hooks_target_output(self):
        self.out.location, self.out.location_group = '/SourceGroup', self.app.incoming_group
        convert_image = self.native('convert_image', self.out)
        opts = {'uuid': 'source', 'destination_group_uuid': self.dest.uuid}
        result = self.data('ocr', mode='convert_image', **opts)
        convert_image.assert_called_once_with(record=self.src, to=self.dest, rotation=None, type=None,
                                              waiting_for_reply=True)
        self.assertEqual((result['location'], result['destination_honored']), ('/SourceGroup', False))
        self.out.location, self.out.location_group = '/Verified', self.dest
        result = self.data('ocr', mode='convert_image', **opts)
        self.assertEqual((result['location'], result['destination_honored']), ('/Verified', True))
        queued = self.data('ocr', mode='convert_image', **opts, waiting_for_reply=False)
        self.assertEqual((queued['queued'], queued['location'], queued['destination_honored']), (True, None, False))
        convert = self.native('convert', self.out)
        self.data('convert_record', **opts, convert_type='markdown')
        convert.assert_called_once_with(self.src, in_=self.dest, to=EnumValue('mkdn'))
        self.app.rule = lambda rec, _: self.app.move(rec, self.hidden)
        hidden = self.result('ocr', mode='convert_image', **opts)
        info = json.loads(hidden['content'][0]['text'])
        self.assertEqual(info['record_view']['visibility'], 'unavailable_or_excluded')
        self.assertEqual((info['location'], info['destination_honored']), (None, False))
        self.assertNotIn(self.out.uuid, json.dumps(hidden))
        self.assertEqual(self.rules(), [(self.out.uuid, 'rv10'), (self.out.uuid, 'rv10'),
                                        (self.out.uuid, 'rv14'), (self.out.uuid, 'rv10')])

    def test_imprint_treats_native_result_as_bool_and_checks_custom_mode(self):
        imprint = self.native('imprint', True)
        configuration = self.native('imprint_configuration', False)
        result = self.data('imprint_pdf', uuid='source', text='Stamp', font='Helvetica', size=12,
                           position='top right', foreground_color=[0, 0, 32768])
        self.assertTrue(result['imprinted'])
        self.assertEqual(result['record_view']['record']['uuid'], 'source')
        imprint.assert_called_once_with(record=self.src, waiting_for_reply=True, text='Stamp', font='Helvetica',
                                        size=12, position=EnumValue('ip03'), foreground_color=[0, 0, 32768])
        args = {'uuid': 'source', 'configuration': 'Stamp'}
        self.assertFalse(self.data('imprint_pdf', **args)['imprinted'])
        configuration.assert_called_once_with('Stamp', record=self.src, waiting_for_reply=True)
        configuration.return_value = True
        self.assertTrue(self.data('imprint_pdf', **args, waiting_for_reply=False)['queued'])
        self.rejected('validation_error', 'imprint_pdf', **args, text='mixed')
        self.rejected('validation_error', 'imprint_pdf', uuid='source', text='incomplete')
        self.assertEqual(self.rules(), [('source', 'rv11')])

    def test_versions_require_an_authorized_original_and_enforce_membership(self):
        self.app.db.versioning = True
        private = self.app.record('private-version', parent=self.hidden)
        get = self.native('get_versions', [self.out, private])
        save = self.native('save_version', self.out)
        restore = self.native('restore_record_with', True)
        self.rejected('privacy_excluded', 'list_versions', uuid=self.hidden.uuid)
        self.rejected('privacy_excluded', 'manage_version', op='save', uuid=self.hidden.uuid)
        self.rejected('privacy_excluded', 'manage_version', op='restore', uuid=self.hidden.uuid, version_uuid=self.out.uuid)
        for native in (get, save, restore):
            native.assert_not_called()
        result = self.data('list_versions', uuid='source')
        self.assertTrue(result['versioning'])
        self.assertEqual([v['uuid'] for v in result['versions']], [self.out.uuid])
        get.assert_called_once_with(record=self.src)
        result = self.data('manage_version', op='save', uuid='source')
        self.assertEqual(result['record_view']['record']['uuid'], self.out.uuid)
        save.assert_called_once_with(record=self.src)
        for version in (self.dest, private):
            self.rejected('invalid_target', 'manage_version', op='restore', uuid='source', version_uuid=version.uuid)
        restore.assert_not_called()
        result = self.data('manage_version', op='restore', uuid='source', version_uuid=self.out.uuid)
        self.assertTrue(result['restored'])
        self.assertEqual(result['record_view']['record']['uuid'], self.src.uuid)
        restore.assert_called_once_with(version=self.out)

    def test_citation_resolution_opts_in_to_writes_and_redacts_record_derived_metadata(self):
        for method, term, option in (('resolve_doi_metadata', 'doi', 'contact_email'),
                                      ('resolve_book_metadata', 'query', 'api_key')):
            with self.subTest(method=method):
                metadata = {'title': 'Resolved title'}
                lookup = self.native(method, metadata)
                args = {term: 'Explicit identifier', option: 'provided'}
                by = 'doi' if term == 'doi' else 'book'
                self.src.parents = [self.app.incoming_group]
                result = self.data('resolve_citation', by=by, uuid='source', **args)
                self.assertEqual(result['metadata'], metadata)
                lookup.assert_called_once_with(**args, record=self.src, apply=False, rename=False)
                self.rejected('validation_error', 'resolve_citation', by=by)
                self.rejected('validation_error', 'resolve_citation', by=by, **args, rename_record=True)

                def resolved(**kwargs):
                    kwargs['record'].name = 'Renamed'
                    return metadata

                lookup.side_effect = resolved
                self.app.rule = lambda rec, _: self.app.move(rec, self.hidden)
                for explicit in (False, True):
                    self.src.parents, self.src.name = [self.app.incoming_group], 'Original'
                    view = self.data('apply_citation', by=by, uuid='source', rename_record=True,
                                     **(args if explicit else {}))
                    self.assertEqual(view['record_view']['visibility'], 'unavailable_or_excluded')
                    self.assertIsNone(view['record_view']['resource_link'])
                    self.assertEqual(view['metadata'], metadata if explicit else None)
                    lookup.assert_called_with(**(args if explicit else {term: None, option: None}),
                                              record=self.src, apply=True, rename=True)
        self.assertEqual(self.rules(), [('source', 'rv0C')] * 4)

    def test_crossref_lookup_and_doi_download_run_only_authorized_import_hook(self):
        search = self.native('search_crossref', [{'title': 'Reference'}])
        self.assertEqual(self.data('search_crossref', query='reference', maximum_results=3),
                         {'matches': [{'title': 'Reference'}]})
        search.assert_called_once_with('reference', maximum_results=3, contact_email=None)
        download = self.native('download_pdf_from_doi', self.out)
        self.rejected('validation_error', 'download_pdf_from_doi', doi='  ', destination_group_uuid=self.dest.uuid)
        self.rejected('privacy_excluded', 'download_pdf_from_doi', doi='10.0/item',
                      destination_group_uuid=self.hidden.uuid)
        download.assert_not_called()
        self.app.rule = lambda rec, _: self.app.move(rec, self.hidden)
        result = self.result('download_pdf_from_doi', doi='10.0/item', destination_group_uuid=self.dest.uuid)
        self.assertFalse(result['isError'], result)
        self.assertEqual(json.loads(result['content'][0]['text'])['record_view']['visibility'], 'unavailable_or_excluded')
        self.assertNotIn(self.out.uuid, json.dumps(result))
        download.assert_called_once_with('10.0/item', to=self.dest, name=None, contact_email=None)
        self.assertEqual(self.rules(), [(self.out.uuid, 'rv02')])
