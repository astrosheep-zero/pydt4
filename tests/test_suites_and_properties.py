"""Offline wire contracts for the standard, text, OCR and imprint suites.

All clients use an injected native Apple Event sender: no application is launched.
"""
import ctypes as C
import plistlib
import subprocess
import struct
import tempfile
import unittest
from pathlib import Path

from pydt4 import AppleEventError, DEVONthink, Record, SmartGroup, UnsupportedFeatureError
from pydt4.aevent import AEDescriptor, AERecord, EnumValue, factory, fourcc, id_spec, pack, unpack
from pydt4.sdef import COMMANDS, TerminologyProfile, load_script_suite, resolve_enum


def client(version):
    events, replies = [], []
    def sender(event, timeout):
        events.append(event)
        reply = factory('appleEventWithEventClass:eventID:targetDescriptor:returnID:transactionID:',
                        fourcc('aevt'), fourcc('ansr'), factory('nullDescriptor').ptr, -1, 0,
                        argtypes=(C.c_uint32, C.c_uint32, C.c_void_p, C.c_int16, C.c_int32))
        if replies:
            reply.put_param('----', replies.pop(0))
        return reply
    return DEVONthink(terminology=version, sender=sender), events, replies


def event_code(event):
    return unpack(event.attribute('evcl')).code, unpack(event.attribute('evid')).code


def selected(event):
    return unpack(event.param('----').coerce('reco').keyword('seld'))


def assert_rgb(test, descriptor, components):
    test.assertEqual(descriptor.type, fourcc('cRGB'))
    test.assertEqual(descriptor.data, struct.pack('=HHH', *components))


class SuiteCommandsTests(unittest.TestCase):
    def test_standard_suite(self):
        for version in ('dt3', 'dt4'):
            with self.subTest(version=version):
                app, events, replies = client(version)
                db = app.databases[0]
                app.close(db, saving='no')
                self.assertEqual(event_code(events[-1]), ('core', 'clos'))
                self.assertEqual(events[-1].param('----').data, db._spec.data)
                self.assertEqual(unpack(events[-1].param('savo')), EnumValue('no  '))
                app.save(db)
                self.assertEqual(event_code(events[-1]), ('core', 'save'))
                app.print_document(db, print_dialog=False, with_properties={
                    'copies': 2, 'collating': True, 'starting_page': 3,
                    'ending_page': 8, 'error_handling': 'detailed', 'target_printer': 'office'})
                e = events[-1]
                self.assertEqual(event_code(e), ('aevt', 'pdoc'))
                self.assertFalse(unpack(e.param('pdlg')))
                settings = e.param('prdt')
                self.assertEqual(settings.type, fourcc('pset'))
                settings = settings.coerce('reco')
                for code, value in [('lwcp', 2), ('lwcl', True), ('lwfp', 3), ('lwlp', 8),
                                    ('lweh', EnumValue('lwdt')), ('trpr', 'office')]:
                    self.assertEqual(unpack(settings.keyword(code)), value)
                app.quit(saving='ask')
                self.assertEqual(event_code(events[-1]), ('aevt', 'quit'))
                self.assertEqual(unpack(events[-1].param('savo')), EnumValue('ask '))
                replies.append(pack(3))
                with self.assertWarns(DeprecationWarning):
                    records = db.records
                self.assertEqual(app.count(records, each='record'), 3)
                self.assertEqual(event_code(events[-1]), ('core', 'cnte'))
                self.assertEqual(events[-1].param('----').data, records._selection.data)
                self.assertEqual(unpack(events[-1].param('kocl')), EnumValue('DTrc'))
                replies.append(pack(True))
                self.assertTrue(app.exists(db))
                self.assertEqual(event_code(events[-1]), ('core', 'doex'))
                replies.append(id_spec('DTrc', 11))
                self.assertIsInstance(app.make('record', with_properties={'name': 'test', 'type': 'markdown'}), Record)
                e = events[-1]
                self.assertEqual(event_code(e), ('core', 'crel'))
                self.assertEqual(unpack(e.param('kocl')), EnumValue('DTrc'))
                self.assertEqual(unpack(e.param('prdt').keyword('pnam')), 'test')
                self.assertEqual(unpack(e.param('prdt').keyword('DTty')), EnumValue('mkdn'))
                for name, code in [('database', 'DTkb'), ('think window', 'thwi'), ('document window', 'cowi'),
                                   ('viewer window', 'brws'), ('tab', 'thtb'), ('tag group', 'DTta'),
                                   ('smart group', 'DTsg' if version == 'dt3' else 'DTsx'),
                                   ('rich text', 'ctxt'), ('DTrm', 'DTrm')]:
                    app.make(name)
                    self.assertEqual(unpack(events[-1].param('kocl')), EnumValue(code))
                if version == 'dt3':
                    path = Path('/tmp/test.txt')
                    app.close(db, saving_in=path)
                    self.assertEqual(unpack(events[-1].param('kfil')), str(path))
                    app.save(db, in_=path, as_='text')
                    self.assertEqual(unpack(events[-1].param('kfil')), str(path))
                    self.assertEqual(unpack(events[-1].param('fltp')), 'text')
                else:
                    before = len(events)
                    with self.assertRaises(UnsupportedFeatureError): app.close(db, saving_in='/tmp/test.txt')
                    with self.assertRaises(UnsupportedFeatureError): app.save(db, as_='text')
                    self.assertEqual(len(events), before)

    def test_print_file_targets_are_dt3_only(self):
        old, events, _ = client('dt3')
        new, rejected, _ = client('dt4')
        for target, paths in [(Path('/tmp/a.pdf'), ['/tmp/a.pdf']), ('/tmp/a.pdf', ['/tmp/a.pdf']),
                              (['/tmp/a.pdf', Path('/tmp/b.pdf')], ['/tmp/a.pdf', '/tmp/b.pdf'])]:
            with self.subTest(target=target):
                old.print_document(target)
                self.assertEqual(event_code(events[-1]), ('aevt', 'pdoc'))
                files = events[-1].param('----')
                self.assertEqual(files.type, fourcc('list'))
                self.assertEqual(unpack(files), paths)
                self.assertEqual([files.item(i).type for i in range(1, files.count + 1)], [fourcc('furl')] * len(paths))
                with self.assertRaisesRegex(UnsupportedFeatureError, 'dt4: printCmd file targets are not supported'):
                    new.print_document(target)
        self.assertEqual(rejected, [])

    def test_specifier_targets_and_detached_objects(self):
        from pydt4 import TextStorage
        for version in ('dt3', 'dt4'):
            app, events, _ = client(version)
            db = app.databases[0]
            for target, spec in [(db, db._spec), (db.contents, db.contents._selection),
                                 (TextStorage(app._bridge, id_spec('ctxt', 4)), id_spec('ctxt', 4))]:
                app.close(target)
                self.assertEqual(events[-1].param('----').data, spec.data)
            before = len(events)
            for target in (Record(None, None), 'not a specifier'):
                with self.assertRaises(TypeError): app.close(target)
                self.assertEqual(len(events), before)

    def test_all_formatting_commands_and_convenience_methods(self):
        commands = {'bold': 'DAbo', 'italicize': 'DAit', 'plain': 'DApl', 'reformat': 'DArf',
                    'scroll_to_visible': 'DAsv', 'strike': 'DAst', 'unbold': 'DAub',
                    'underline': 'DAun', 'unitalicize': 'DAui', 'unstrike': 'DAus',
                    'ununderline': 'DAuu'}
        from pydt4 import TextStorage
        for version in ('dt3', 'dt4'):
            app, events, _ = client(version)
            text = TextStorage(app._bridge, id_spec('ctxt', 1))
            for name, code in commands.items():
                with self.subTest(version=version, method=name):
                    for invoke in (lambda: getattr(app, name)(text), lambda: getattr(text, name)()):
                        invoke()
                        self.assertEqual(event_code(events[-1]), ('OETS', code))
                        self.assertEqual(events[-1].param('----').data, text._spec.data)

    def test_ocr_and_imprint_wire_differences_and_colors(self):
        for version in ('dt3', 'dt4'):
            app, events, _ = client(version)
            rec = app.databases[0].contents[0]
            old = version == 'dt3'
            with self.subTest(version=version):
                app.ocr(file='/tmp/a.png', attributes={'author': 'Ada', 'title': 'A'},
                        rotation=90, to=rec, type='pdf', waiting_for_reply=False)
                e = events[-1]
                self.assertEqual(event_code(e), ('DTor', 'OCR1'))
                self.assertEqual(unpack(e.param('furl')), '/tmp/a.png')
                self.assertEqual(unpack(e.param('OCRb')), 90)
                self.assertEqual(unpack(e.param('OCRd' if old else 'FIty')), EnumValue('pdf '))
                self.assertFalse(unpack(e.param('OCRc')))
                attrs = e.param('OCRa')
                self.assertEqual(attrs.type, fourcc('reco' if old else 'PDFp'))
                attrs = attrs.coerce('reco')
                self.assertEqual(unpack(attrs.keyword('DNau')), 'Ada')
                self.assertEqual(unpack(attrs.keyword('DNti')), 'A')
                app.convert_image(record=rec, type='pdf', rotation=180, waiting_for_reply=False)
                self.assertEqual(event_code(events[-1]), ('DTor', 'OCR0'))
                self.assertEqual(unpack(events[-1].param('OCRd' if old else 'FIty')), EnumValue('pdf '))
                app.imprinter_configuration_names()
                self.assertEqual(event_code(events[-1]), ('DTim', 'ICN1'))
                app.imprint_configuration('preset', record=rec, waiting_for_reply=False)
                e = events[-1]
                self.assertEqual(event_code(e), ('DTim', 'IMP0'))
                self.assertEqual(unpack(e.param('----')), 'preset')
                self.assertEqual(e.param('IMrc').data, rec._spec.data)
                self.assertFalse(unpack(e.param('IMP2' if old else 'OCRc')))
                app.imprint(record=rec, text='hello', font='Helvetica', size=12, position='center',
                            background_color=(1, 2, 65535), foreground_color=(4, 5, 6),
                            border_color=(7, 8, 9), border_style='rounded rectangle',
                            occurrence='odd pages', x_offset=0, y_offset=-2, underlined=True,
                            waiting_for_reply=False)
                e = events[-1]
                self.assertEqual(event_code(e), ('DTim', 'IMW1'))
                for code, value in [('IF02' if old else 'font', 'Helvetica'),
                                    ('IF03' if old else 'ptsz', 12),
                                    ('IF04' if old else 'kpos', EnumValue('ip05')),
                                    ('IF05' if old else 'DAun', True),
                                    ('IMP2' if old else 'OCRc', False), ('IF08', EnumValue('ibs3')),
                                    ('IF13', EnumValue('iot4')), ('IF11', 0), ('IF12', -2)]:
                    self.assertEqual(unpack(e.param(code)), value)
                for code, value in [('IMBK', (1, 2, 65535)), ('IMFC', (4, 5, 6)), ('IMBC', (7, 8, 9))]:
                    assert_rgb(self, e.param(code), value)

    def test_enum_labels_and_filter_without_profile(self):
        examples = [('SaveOptions', 'yes', 'yes '), ('PrintingErrorHandling', 'detailed', 'lwdt'),
                    ('TextAlignment', 'center', 'DAa1'), ('OCRConvertType', 'pdf', 'pdf '),
                    ('OCRConvertType', 'PDF document', 'pdf '), ('OCRConvertType', 'Annotation', 'anno'),
                    ('OCRConvertType', 'Annotate document', 'anno'),
                    ('BorderStyleType', 'rectangle', 'ibs2'), ('ImprintPosition', 'center', 'ip05'),
                    ('ImprintPosition', 'centered', 'ip05'), ('OccurrenceType', 'every page', 'iot1')]
        for version in ('dt3', 'dt4'):
            profile = TerminologyProfile(version)
            for domain, label, code in examples:
                with self.subTest(version=version, domain=domain, label=label):
                    self.assertEqual(profile.resolve_enum(domain, label), EnumValue(code))
        from pydt4 import TextStorage
        comparison = (TextStorage.alignment == 'center').desc.coerce('reco')
        self.assertEqual(unpack(comparison.keyword('obj2')), EnumValue('DAa1'))
        self.assertEqual(resolve_enum('TextAlignment', 'center'), EnumValue('DAa1'))

    def test_inherited_suite_event_class(self):
        suite = {'AppleEventCode': 'Zzzz', 'Commands': {'novelCmd': {
            'AppleEventClassCode': '', 'AppleEventCode': 'zz99'}}}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'extension.scriptSuite'
            path.write_bytes(plistlib.dumps(suite))
            for version in ('dt3', 'dt4'):
                profile = TerminologyProfile(version).with_script_suite(path)
                app, events, _ = client(version)
                extended = DEVONthink(terminology=profile, sender=app._bridge.sender)
                extended.call_command('novel')
                self.assertEqual(event_code(events[-1]), ('Zzzz', 'zz99'))
                self.assertNotIn('novelCmd', app.terminology.commands)
            try:
                load_script_suite(path)
                self.assertEqual(TerminologyProfile('dt3').commands['novelCmd']['AppleEventClassCode'], 'Zzzz')
            finally:
                COMMANDS.pop('novelCmd', None)


class DescriptorsAndPropertiesTests(unittest.TestCase):
    def test_rgb_properties_and_record_arguments(self):
        from pydt4 import TextStorage
        rgb = (0, 32768, 65535)
        for version in ('dt3', 'dt4'):
            with self.subTest(version=version):
                app, events, replies = client(version)
                record = app.databases[0].contents[0]
                text = TextStorage(app._bridge, id_spec('ctxt', 1))
                for obj, name, code in [(record, 'color', 'colr'), (text, 'color', 'colr'), (text, 'background', 'DAbc')]:
                    setattr(obj, name, list(rgb))
                    self.assertEqual(selected(events[-1]), EnumValue(code))
                    assert_rgb(self, events[-1].param('data'), rgb)
                    comparison = (getattr(type(obj), name) == rgb).to_descriptor(app.terminology, type(obj))
                    assert_rgb(self, comparison.coerce('reco').keyword('obj2'), rgb)
                app.create_record_with({'color': rgb})
                assert_rgb(self, events[-1].param('----').keyword('colr'), rgb)
                app.make('record', with_properties={'colr': rgb})
                assert_rgb(self, events[-1].param('prdt').keyword('colr'), rgb)
                app.make('rich text', with_properties={'color': rgb, 'background': rgb})
                for code in ('colr', 'DAbc'):
                    assert_rgb(self, events[-1].param('prdt').keyword(code), rgb)
                record.color = AEDescriptor.raw('cRGB', struct.pack('=HHH', *rgb))
                assert_rgb(self, events[-1].param('data'), rgb)
                record.color = None
                self.assertEqual(unpack(events[-1].param('data')), EnumValue('msng'))
                replies.append(pack(EnumValue('msng')))
                self.assertIsNone(record.color)
                before = len(events)
                for invalid, error in [((False, 2, 3), TypeError), ((1, '2', 3), TypeError),
                                       ((1, 2), ValueError), ((0, -1, 65536), ValueError)]:
                    with self.assertRaises(error): record.color = invalid
                self.assertEqual(len(events), before)

    def test_attachment_file_name_wire_type(self):
        from pydt4 import AttachmentTextStorage
        path = Path('/tmp/a')
        for version, wire in [('dt3', 'utxt'), ('dt4', 'furl')]:
            with self.subTest(version=version):
                app, events, _ = client(version)
                attachment = AttachmentTextStorage(app._bridge, id_spec('atts', 1))
                for value in (str(path), path):
                    attachment.file_name = value
                    self.assertEqual(selected(events[-1]), EnumValue('atfn'))
                    data = events[-1].param('data')
                    self.assertEqual(data.type, fourcc(wire))
                    self.assertEqual(unpack(data), str(path))
                comparison = (AttachmentTextStorage.file_name == path).to_descriptor(app.terminology, AttachmentTextStorage)
                self.assertEqual(comparison.coerce('reco').keyword('obj2').type, fourcc(wire))
                app.make('attachment', with_properties={'file_name': str(path)})
                self.assertEqual(events[-1].param('prdt').keyword('atfn').type, fourcc(wire))
                for value in (None, EnumValue('msng')):
                    attachment.file_name = value
                    self.assertEqual(unpack(events[-1].param('data')), EnumValue('msng'))

    def test_property_writes_and_convenience_commands(self):
        from pydt4 import TextStorage, ThinkWindow, ThinkTab, DocumentWindow
        for version in ('dt3', 'dt4'):
            app, events, _ = client(version)
            db = app.databases[0]
            record = db.contents[0]
            window = ThinkWindow(app._bridge, id_spec('thwi', 1))
            tab = ThinkTab(app._bridge, id_spec('thtb', 1))
            document = DocumentWindow(app._bridge, id_spec('cowi', 1))
            text = TextStorage(app._bridge, id_spec('ctxt', 1))
            cases = [(window, 'index', 'pidx', 2), (window, 'visible', 'pvis', True),
                     (window, 'miniaturized', 'pmnd', True), (window, 'zoomed', 'pzum', True),
                     (window, 'text_storage', 'ctxt', text), (window, 'selected_text', 'subs', text),
                     (tab, 'text_storage', 'ctxt', text), (tab, 'selected_text', 'subs', text),
                     (record, 'text_storage', 'ctxt', text),
                     (document, 'content_record', 'DTrc' if version == 'dt3' else 'DTdr', record),
                     (text, 'text_content', 'ctxt' if version == 'dt3' else 'DNtc', 'hello'),
                     (text, 'text', 'ctxt' if version == 'dt3' else 'DNtc', 'hello'),
                     (text, 'alignment', 'DAta', 'center')]
            cases += [(text, name, code, value) for name, code, value in [
                ('font','font','Helvetica'), ('size','ptsz',12), ('baseline_offset','DAbo',1.0),
                ('first_line_head_indent','DAfl',1.0), ('head_indent','DAhi',1.0),
                ('tail_indent','DAti',1.0), ('line_spacing','DAls',1.0),
                ('maximum_line_height','DAmx',1.0), ('minimum_line_height','DAmi',1.0),
                ('paragraph_spacing','DAps',1.0), ('underlined','DAun',True),
                ('superscript','DAss',1), ('url','pURL','https://example.com')]]
            for obj, name, code, value in cases:
                with self.subTest(version=version, property=name):
                    setattr(obj, name, value)
                    self.assertEqual(event_code(events[-1]), ('core', 'setd'))
                    self.assertEqual(selected(events[-1]), EnumValue(code))
            for obj in (db, window, tab):
                obj.close(saving='no')
                self.assertEqual(event_code(events[-1]), ('core', 'clos'))
                self.assertEqual(events[-1].param('----').data, obj._spec.data)
            for obj in (window, tab):
                obj.save()
                self.assertEqual(event_code(events[-1]), ('core', 'save'))
                self.assertEqual(events[-1].param('----').data, obj._spec.data)
            if version == 'dt4':
                for obj, name, code, value in [(app, 'strict_duplicate_recognition', 'DTrg', True),
                    (db, 'versioning', 'DTvs', True), (db, 'exclude_from_chat', 'DTxi', True),
                    (db, 'spotlight_indexing', 'DTsi', True), (db, 'case_insensitive_tagging', 'DTtc', True),
                    (record, 'sheet_source', 'shts', 'x'), (record, 'exclude_from_chat', 'DTxi', True),
                    (text, 'multiple_line_height', 'DAlh', 1.0)]:
                    setattr(obj, name, value)
                    self.assertEqual(selected(events[-1]), EnumValue(code))
                with self.assertRaises(AttributeError):
                    setattr(record, 'unlinked_wiki_links', ['x'])

    def test_rectangle_color_and_undeclared_typed_record(self):
        self.assertEqual(unpack(AEDescriptor.raw('qdrt', struct.pack('=hhhh', 2, 1, 4, 3))), [1, 2, 3, 4])
        self.assertEqual(unpack(AEDescriptor.raw('cRGB', struct.pack('=HHH', 1, 32768, 65535))), [1, 32768, 65535])
        typed = pack(AERecord({'pnam': 'x'})).coerce('zzzz')
        self.assertIsInstance(unpack(typed), AEDescriptor)

    def test_schema_driven_result_records_and_missing(self):
        for version in ('dt3', 'dt4'):
            app, _, replies = client(version)
            with self.subTest(version=version):
                replies.append(pack(AERecord({'DTus': 'Ada'})).coerce('ATHr'))
                self.assertEqual(app.enter_user_password(), {'DTus': 'Ada'})
                replies.append(pack(EnumValue('msng')))
                self.assertIsNone(app.enter_user_password())
                replies.append(pack(AERecord({'pnam': 'chosen', 'DTdg': id_spec('DTpr', 1)})).coerce('GSLr'))
                result = app.select_group()
                self.assertEqual(result['pnam'], 'chosen')
                self.assertIsInstance(result['DTdg'], Record)
                replies.append(id_spec('DTrc', 1))
                self.assertIsInstance(app.select_group(), Record)
                replies.append(AEDescriptor.raw('msng', b''))
                self.assertIsNone(app.select_group())
                replies.append(pack(AERecord({'HTst': 200})).coerce('HTrs'))
                self.assertEqual(app.last_downloaded_response, {'HTst': 200})
                replies.append(pack(EnumValue('msng')))
                self.assertIsNone(app.last_downloaded_response)
                replies.append(pack([pack(AERecord({'DNti': 'item'})).coerce('RDLp')]))
                self.assertEqual(app.reading_list, [{'DNti': 'item'}])

    def test_property_codes_access_and_version_gates(self):
        from pydt4 import TextStorage, ThinkWindow, DocumentWindow, ThinkTab, AttachmentTextStorage
        shared = [
            ('app', [('name','pnam'), ('frontmost','pisf'), ('version','vers')]),
            ('window', [('id','ID  '), ('name','pnam'), ('index','pidx'), ('visible','pvis'),
                        ('closeable','hclb'), ('miniaturizable','ismn'), ('miniaturized','pmnd'),
                        ('resizable','prsz'), ('zoomable','iszm'), ('zoomed','pzum'),
                        ('text_storage','ctxt'), ('selected_text','subs')]),
            ('text', [('font','font'), ('size','ptsz'), ('color','colr'), ('background','DAbc'),
                      ('baseline_offset','DAbo'), ('first_line_head_indent','DAfl'), ('head_indent','DAhi'),
                      ('tail_indent','DAti'), ('line_spacing','DAls'), ('maximum_line_height','DAmx'),
                      ('minimum_line_height','DAmi'), ('paragraph_spacing','DAps'), ('underlined','DAun'),
                      ('superscript','DAss'), ('alignment','DAta'), ('url','pURL')]),
            ('attachment', [('file_name','atfn')]), ('record', [('text_storage','ctxt'), ('geolocation','gloc')]),
            ('tab', [('text_storage','ctxt'), ('selected_text','subs')])]
        gated = [('app', [('current_chat_engine','DTci'), ('current_chat_model','DTcd'), ('label_names','DTln'), ('meta_data_definitions','MDds'), ('metadata_definitions','MDds'), ('strict_duplicate_recognition','DTrg')]),
                 ('db', [('versioning','DTvs'), ('versions_group','DTvg'), ('exclude_from_chat','DTxi'), ('spotlight_indexing','DTsi'), ('case_insensitive_tagging','DTtc'), ('filename','DTfe')]),
                 ('record', [('markdown_source','mkds'), ('front_matter','DTfm'), ('sheet_source','shts'), ('exclude_from_chat','DTxi'), ('has_text_layer','DThl'), ('isbn','isbn'), ('language','lang'), ('location_with_name','DTlx'), ('original_name','onam'), ('unlinked_wiki_links','DTuw'), ('attributes_modification_date','DTar')]),
                 ('window', [('plain_text','DTpl')]), ('tab', [('plain_text','DTpl')]), ('text', [('multiple_line_height','DAlh')])]
        for version in ('dt3', 'dt4'):
            app, events, _ = client(version)
            objects = {'app': app, 'db': app.databases[0], 'record': app.databases[0].contents[0],
                       'window': ThinkWindow(app._bridge, id_spec('thwi', 1)),
                       'document': DocumentWindow(app._bridge, id_spec('cowi', 1)),
                       'tab': ThinkTab(app._bridge, id_spec('thtb', 1)),
                       'text': TextStorage(app._bridge, id_spec('ctxt', 1)),
                       'attachment': AttachmentTextStorage(app._bridge, id_spec('atts', 1))}
            for group, properties in shared + gated:
                for name, code in properties:
                    with self.subTest(version=version, group=group, property=name):
                        before = len(events)
                        if version == 'dt3' and (group, properties) in gated:
                            with self.assertRaises(UnsupportedFeatureError): getattr(objects[group], name)
                            self.assertEqual(len(events), before)
                        else:
                            getattr(objects[group], name)
                            self.assertEqual(selected(events[-1]), EnumValue(code))
            for name, code in [('content_record', 'DTrc' if version == 'dt3' else 'DTdr'),
                               ('record', 'DTrc')]:
                getattr(objects['document'], name)
                self.assertEqual(selected(events[-1]), EnumValue(code))
            for name in ('text', 'text_content'):
                getattr(objects['text'], name)
                self.assertEqual(selected(events[-1]), EnumValue('ctxt' if version == 'dt3' else 'DNtc'))
            if version == 'dt3':
                with self.assertRaises(UnsupportedFeatureError): objects['record'].geolocation = 'x'
                for operation in (lambda: setattr(objects['record'], 'sheet_source', 'x'),
                                  lambda: objects['db'].contents[['name', 'markdown_source']],
                                  lambda: objects['db'].contents.whose(Record.markdown_source == 'x')):
                    before = len(events)
                    with self.assertRaises(UnsupportedFeatureError): operation()
                    self.assertEqual(len(events), before)
            else:
                objects['record'].geolocation = 'x'
                self.assertEqual(selected(events[-1]), EnumValue('gloc'))
                self.assertEqual(unpack(events[-1].param('data')), 'x')

    def test_text_elements_ranges_and_class_mapping(self):
        from pydt4 import TextStorage, AttachmentTextStorage
        for version in ('dt3', 'dt4'):
            app, _, _ = client(version)
            text = TextStorage(app._bridge, id_spec('ctxt', 1))
            for name, native in [('attribute_runs','catr'), ('characters','cha '), ('paragraphs','cpar'), ('words','cwor'), ('attachments','atts')]:
                with self.subTest(version=version, element=name):
                    collection = getattr(text, name)
                    want = 'ctxt' if version == 'dt3' and native != 'atts' else native
                    self.assertEqual(collection._want, want)
                    cls = AttachmentTextStorage if native == 'atts' else TextStorage
                    self.assertIsInstance(collection[0], cls)
                    self.assertIsInstance(unpack(id_spec(native, 1), app._bridge), cls)
                    range_obj = collection.range(2, 4)
                    spec = range_obj._spec.coerce('reco')
                    self.assertEqual(unpack(spec.keyword('want')), EnumValue(want))
                    self.assertEqual(unpack(spec.keyword('form')), EnumValue('rang'))
                    bounds = spec.keyword('seld').coerce('reco')
                    for keyword, index in [('star', 2), ('stop', 4)]:
                        boundary = bounds.keyword(keyword).coerce('reco')
                        self.assertEqual(unpack(boundary.keyword('seld')), index)
                        self.assertEqual(boundary.keyword('from').type, fourcc('ccnt'))
                    self.assertEqual(spec.keyword('from').data, text._spec.data)


class BatchAndRuleTests(unittest.TestCase):
    def test_projection_writes_once_with_selected_container(self):
        for version in ('dt3', 'dt4'):
            with self.subTest(version=version):
                app, events, _ = client(version)
                records = app.databases[0].contents
                filtered = records.whose(Record.name.contains('fixture'))
                records['tags'] = ['kept', '東京']
                filtered.attached_script = None
                self.assertEqual([event_code(e) for e in events], [('core', 'setd')] * 2)
                for event, selection, code, value in (
                    (events[0], records, 'tags', ['kept', '東京']),
                    (events[1], filtered, 'DTac', EnumValue('msng')),
                ):
                    self.assertEqual(selected(event), EnumValue(code))
                    prop = event.param('----').coerce('reco')
                    self.assertEqual(prop.keyword('from').data, selection._selection.data)
                    self.assertEqual(unpack(event.param('data')), value)
                for name in ('uuid', 'not_a_property'):
                    with self.assertRaises(AttributeError):
                        records[name] = None
                    with self.assertRaises(AttributeError):
                        setattr(records, name, None)
                self.assertEqual(len(events), 2)

    def test_smart_group_creation_and_nullable_fields(self):
        for version, want in [('dt3', 'DTsg'), ('dt4', 'DTsx')]:
            with self.subTest(version=version):
                app, events, replies = client(version)
                parent = app.databases[0].contents[0]
                for alias, data_type in [('type', 'smart group'), ('record_type', 'DTsg'), ('DTty', EnumValue('DTsg'))]:
                    replies.append(id_spec(want, 11))
                    result = app.create_record_with({alias: data_type, 'search group': parent,
                        'search_term': 'fixture', 'exclude_subgroups': True, 'highlight_occurrences': False})
                    self.assertIsInstance(result, SmartGroup)
                    fields = events[-1].param('----')
                    self.assertEqual(unpack(fields.keyword('DTty')), EnumValue('DTsg'))
                    self.assertEqual(fields.keyword('DTqg').data, parent._spec.data)
                    for code, value in [('DTqt', 'fixture'), ('DTqx', True), ('DTqh', False)]:
                        self.assertEqual(unpack(fields.keyword(code)), value)
                app.create_record_with({'type': 'smart_group', 'DTty': EnumValue('DTsg'),
                                        'search_group': None, 'search_predicates': None})
                fields = events[-1].param('----')
                for code in ('DTqt', 'DTqg'):
                    self.assertEqual(unpack(fields.keyword(code)), EnumValue('msng'))
                count = len(events)
                with self.assertRaisesRegex(ValueError, 'Conflicting'):
                    app.create_record_with({'record_type': 'markdown', 'DTty': 'DTsg'})
                self.assertEqual(len(events), count)
                for descriptor in (AEDescriptor.raw('msng', b''), pack(EnumValue('msng'))):
                    for attribute, spec in [('reminder', parent), ('search_group', result), ('search_term', result)]:
                        replies.append(descriptor)
                        self.assertIsNone(getattr(spec, attribute))
                parent.clear_reminder()
                self.assertEqual(event_code(events[-1]), ('core', 'setd'))
                self.assertEqual(selected(events[-1]), EnumValue('DTrm'))
                self.assertEqual(unpack(events[-1].param('data')), EnumValue('msng'))

    def test_dispatch_rule_event_is_single_record_and_profile_aware(self):
        for version in ('dt3', 'dt4'):
            with self.subTest(version=version):
                app, events, replies = client(version)
                records = app.databases[0].contents
                record = records[0]
                replies.append(pack(True))
                self.assertIs(app.dispatch_rule_event(record, 'creation event'), True)
                event = events[-1]
                self.assertEqual(event_code(event), ('DTpa', 'cda0'))
                self.assertEqual(unpack(event.param('DTtr')), EnumValue('rv01'))
                self.assertEqual(event.param('DTrc').data, record._spec.data)
                self.assertIsNone(event.param('pnam'))
                for invalid in ([record], Record(None, record._spec), Record(app._bridge, None), records.range(1, 2),
                                Record(app._bridge, records._selection), client(version)[0].databases[0].contents[0]):
                    with self.assertRaises(TypeError):
                        app.dispatch_rule_event(invalid, 'rv01')
                for trigger in ('rv00', 'no event', EnumValue('xxxx')):
                    with self.assertRaises(ValueError):
                        app.dispatch_rule_event(record, trigger)
                self.assertEqual(len(events), 1)
                for trigger in ('rv15', 'rv16', 'rv17', 'rv18'):
                    if version == 'dt3':
                        with self.assertRaises(UnsupportedFeatureError):
                            app.dispatch_rule_event(record, trigger)
                    else:
                        replies.append(pack(False))
                        self.assertIs(app.dispatch_rule_event(record, trigger), False)
                        self.assertEqual(unpack(events[-1].param('DTtr')), EnumValue(trigger))


def chunk(tag, payload, *, count=None):
    return tag + struct.pack('>I', len(payload) if count is None else count) + payload


def rule_action(opcode, *, text=None, identifier=None, tail=b'', native=True):
    encode = 'utf-16-be' if native else 'utf-8'
    body = b''
    for tag, value in [(b'TEXT', text), (b'IDNT', identifier)]:
        if value is not None:
            data = value if isinstance(value, bytes) else value.encode(encode)
            body += chunk(tag, data, count=len(data) // 2 if native else len(data))
    extra = struct.pack('>4BI', opcode, 0, 0, 0, 7)
    body += b'XTRA\x08' + extra if native else chunk(b'XTRA', extra)
    if not native:
        return chunk(b'RLAT', body + tail + b'KSTP')
    return chunk(b'CLAS', 'KAction'.encode(encode), count=7) + chunk(b'RLAT', body + tail + b'KSTP')


def rule_data(*actions, mask=1, native=True):
    dbid = 'test'.encode('utf-16-be' if native else 'utf-8')
    base_extra = b'XTRA\x03abc' if native else chunk(b'XTRA', b'abc')
    return (bytes(58) + chunk(b'DBID', dbid, count=4) + base_extra + b'KSTPKEVE'
            + struct.pack('>Q', mask) + b'KACT' + b''.join(actions) + b'KSTPKSTP')


class AutomationConfigTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.support = self.root / 'support'
        self.scripts = self.root / 'scripts'
        self.bundled = self.root / 'bundled'
        self.templates = self.support / 'Templates.noindex'
        for folder in (self.scripts, self.bundled, self.templates):
            folder.mkdir(parents=True)
        self.app, self.events, self.replies = client('dt4')

    def write_plist(self, name, config):
        (self.support / name).write_bytes(plistlib.dumps(config, fmt=plistlib.FMT_BINARY))

    def compile(self, destination, source):
        destination.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(['/usr/bin/osacompile', '-o', str(destination), '-e', source],
                       cwd=self.root, check=True, capture_output=True, text=True)

    def test_read_configuration_lists_and_action_details(self):
        self.assertEqual(self.app.custom_metadata_fields(support_dir=self.support), [])
        self.write_plist('CustomMetaData.plist', [
            {'identifier': 'choices', 'title': 'Choices', 'type': 'set', 'values': ['a', 'b']},
            {'identifier': 'disabled', 'type': 'text', 'disabled': True},
        ])
        metadata = self.app.custom_metadata_fields(support_dir=self.support)
        self.assertEqual([row['identifier'] for row in metadata], ['choices'])
        self.assertEqual(metadata[0]['values'], ['a', 'b'])
        self.assertEqual([row['enabled'] for row in self.app.custom_metadata_fields(
            support_dir=self.support, include_disabled=True)], [True, False])

        mask = 1 << 45 | 4
        good = rule_data(rule_action(27, text='Do not look for KSTP here 🚀', identifier='local-id'),
                         rule_action(6, text='fixture.scpt'), rule_action(48), rule_action(13), mask=mask)
        self.write_plist('SmartRules.plist', [{'name': 'Nested', 'Children': [{'name': 'rule', 'data': good}]},
            {'name': 'Disabled folder', 'Enabled': False, 'Children': [{'name': 'off', 'data': good}]}])
        summaries = self.app.smart_rules(support_dir=self.support)
        self.assertEqual(len(summaries), 1)
        summary = summaries[0]
        self.assertEqual(summary['path'], ['Nested', 'rule'])
        self.assertEqual(summary['trigger_mask'], mask)
        self.assertEqual(summary['action_opcodes'], [27, 6, 48, 13])
        self.assertEqual(summary['decode_status'], 'ok')
        self.assertIs(summary['risk_known'], True)
        self.assertEqual(summary['flags'], dict(interactive=True, script=True, external_or_ai=True, destructive=True))
        self.assertNotIn('action_details', summary)
        full, off = self.app.smart_rules(support_dir=self.support, include_disabled=True, include_details=True)
        self.assertEqual(full['action_details'][0]['text'], 'Do not look for KSTP here 🚀')
        self.assertEqual(full['action_details'][0]['identifier'], 'local-id')
        self.assertEqual(full['action_details'][1]['text'], 'fixture.scpt')
        self.assertTrue(off['enabled'])
        self.assertFalse(off['effective_enabled'])

        payload = plistlib.dumps({'label': '試験'}, fmt=plistlib.FMT_BINARY)
        alternate = rule_data(rule_action(49, text=payload, identifier='input', native=False), native=False)
        self.write_plist('BatchProcessing.plist', [{'name': 'fixture', 'data': alternate}])
        batch = self.app.batch_configurations(support_dir=self.support, include_details=True)[0]
        self.assertTrue(batch['flags']['interactive'])
        self.assertTrue(batch['risk_known'])
        self.assertEqual(batch['action_details'][0]['text'], {'label': '試験'})
        self.assertEqual(batch['action_details'][0]['identifier'], 'input')
        legacy, _, _ = client('dt3')
        self.assertEqual(legacy.smart_rules(support_dir=self.support), summaries)
        with self.assertRaises(UnsupportedFeatureError):
            legacy.batch_configurations(support_dir=self.support)
        self.assertEqual(self.events, [])

    def test_partial_and_opaque_rules_fail_closed(self):
        self.write_plist('SmartRules.plist', [
            {'name': 'unknown', 'data': rule_data(rule_action(200))},
            {'name': 'partial', 'data': rule_data(rule_action(49, tail=chunk(b'NEXT', b'opaque')), rule_action(13))},
            {'name': 'truncated', 'data': rule_data(rule_action(6))[:-8]},
            {'name': 'opaque', 'data': b'garbage KEVE KACT RLAT XTRA'},
        ])
        rows = self.app.smart_rules(support_dir=self.support)
        self.assertEqual([row['decode_status'] for row in rows], ['ok', 'partial', 'partial', 'opaque'])
        self.assertFalse(any(row['risk_known'] for row in rows))
        self.assertEqual(rows[0]['action_opcodes'], [200])
        self.assertTrue(rows[1]['flags']['interactive'])
        self.assertTrue(rows[1]['flags']['destructive'])
        self.assertTrue(rows[2]['flags']['script'])
        self.assertEqual(rows[3]['action_opcodes'], [])

    def test_config_read_limits(self):
        path = self.support / 'CustomMetaData.plist'
        with path.open('wb') as file:
            file.truncate(16 * 1024 * 1024 + 1)
        with self.assertRaisesRegex(ValueError, '16 MiB'):
            self.app.custom_metadata_fields(support_dir=self.support)
        self.write_plist(path.name, [{}] * 5001)
        with self.assertRaisesRegex(ValueError, 'limit'):
            self.app.custom_metadata_fields(support_dir=self.support)
        nested = []
        for i in range(18):
            nested = [{'name': str(i), 'Children': nested}]
        self.write_plist('SmartRules.plist', nested)
        with self.assertRaisesRegex(ValueError, 'depth'):
            self.app.smart_rules(support_dir=self.support)

    def test_automation_inventory_and_path_confines(self):
        (self.scripts / 'Menu').mkdir()
        (self.scripts / 'Menu/one.applescript').write_text('return 1')
        (self.scripts / 'Menu/linked.scpt').symlink_to(self.root / 'outside.scpt')
        (self.root / 'outside.scpt').touch()
        (self.scripts / 'Menu/invalid.scptd').mkdir()
        (self.scripts / 'Menu/invalid.scptd/link').symlink_to(self.root / 'outside.scpt')
        (self.bundled / 'Toolbar').mkdir()
        (self.bundled / 'Toolbar/example.js').touch()
        (self.templates / 'Category/Bundle.dtTemplate').mkdir(parents=True)
        (self.templates / 'Category/Bundle.dtTemplate/content.txt').touch()
        (self.templates / 'Category/Script.templatescriptd').mkdir()
        (self.templates / 'plain.md').touch()
        inventory_options = dict(scripts_dir=self.scripts, bundled_scripts_dir=self.bundled, support_dir=self.support)
        inventory = self.app.automation_inventory(**inventory_options)
        self.assertCountEqual(inventory['scripts'], [
            dict(relative_path='Menu/one.applescript', scope='user_scripts', category='menu', format='applescript'),
            dict(relative_path='Toolbar/example.js', scope='bundled_scripts', category='toolbar', format='jxa'),
        ])
        kinds = {row['relative_path']: row['kind'] for row in inventory['templates']}
        self.assertEqual(kinds, {'Category/Bundle.dtTemplate': 'static_template', 'plain.md': 'static_template',
                                 'Category/Script.templatescriptd': 'scripted_template'})
        self.assertEqual(len(self.app.automation_inventory(**inventory_options, include_bundled_scripts=False)['scripts']), 1)
        for relative in ('../outside.scpt', 'Menu/linked.scpt', 'Menu/invalid.scptd', str(self.root / 'outside.scpt')):
            with self.subTest(relative=relative), self.assertRaises(ValueError):
                self.app.resolve_automation_path('script', relative, **inventory_options)
        with self.assertRaisesRegex(ValueError, 'atomic'):
            self.app.resolve_automation_path('template', 'Category/Bundle.dtTemplate/content.txt', **inventory_options)
        with self.assertRaises(UnsupportedFeatureError):
            self.app.run_automation_script('Toolbar/example.js', scope='bundled_scripts', bundled_scripts_dir=self.bundled)

    def test_compiled_scripts_inspect_and_execute_binary_handlers(self):
        relative = 'Script Output/Echo "quote" \\日本.scpt'
        self.compile(self.scripts / relative, '''on run
    return "standalone"
end run
on scriptOutput(theRecord, theInput)
    return {theRecord is missing value, theInput}
end scriptOutput
on performSmartRule(theRecords)
    return count theRecords
end performSmartRule
on performReminder(theRecord)
    error "fixture failure" number 14534
end performReminder
on demoUI()
    display alert "not executed"
end demoUI''')
        info = self.app.inspect_automation_script(relative, scripts_dir=self.scripts)
        self.assertIn('fixture failure', info['source'])
        self.assertCountEqual(info['handlers'], ['run', 'performSmartRule', 'scriptOutput', 'performReminder'])
        self.assertIs(info['interactive_ui'], True)
        value = ['quote" backslash\\\n日本🚀', 47, False, ['nested']]
        self.assertEqual(self.app.run_automation_script(relative, scripts_dir=self.scripts, script_input=value), [True, value])
        self.assertEqual(self.app.run_automation_script(relative, scripts_dir=self.scripts, entrypoint='run'), 'standalone')
        self.assertEqual(self.app.run_automation_script(relative, scripts_dir=self.scripts, entrypoint='perform_smart_rule'), 0)
        with self.assertRaises(AppleEventError) as failure:
            self.app.run_automation_script(relative, scripts_dir=self.scripts, entrypoint='perform_reminder')
        self.assertEqual(failure.exception.code, 14534)
        self.assertIn('fixture failure', failure.exception.message)
        self.assertEqual((failure.exception.event_class, failure.exception.event_id), ('ascr', 'psbr'))
        bundle = self.scripts / 'Fixture.scptd'
        self.compile(bundle, 'return "bundle"')
        self.assertEqual(self.app.inspect_automation_script(bundle.name, scripts_dir=self.scripts)['handlers'], ['run'])
        self.assertEqual(self.app.run_automation_script(bundle.name, scripts_dir=self.scripts), 'bundle')
        source = self.scripts / 'Text.applescript'
        source.write_text('''-- choose file
on scriptOutput(theRecord, theInput)
    return {theRecord is missing value, "display dialog", theInput is missing value}
end scriptOutput''', encoding='utf-8')
        self.assertFalse(self.app.inspect_automation_script(source.name, scripts_dir=self.scripts)['interactive_ui'])
        self.assertEqual(self.app.run_automation_script(source.name, scripts_dir=self.scripts), [True, 'display dialog', True])
        self.assertEqual(self.events, [])

    def test_instantiate_static_and_compiled_scripted_templates(self):
        folder = self.app.databases[0].contents[0]
        static = self.templates / 'a static.dtTemplate'
        static.mkdir()
        (static / 'fixture.md').write_text('fixture')
        self.replies.append(id_spec('DTrc', 'fixture-record'))
        imported = self.app.instantiate_template(static.name, to=folder, support_dir=self.support)
        self.assertEqual(imported['kind'], 'static_template')
        self.assertIsInstance(imported['record'], Record)
        self.assertIsNone(imported['script_result'])
        self.assertEqual(event_code(self.events[0])[0], 'DTpa')
        self.assertEqual(unpack(self.events[0].param('----')), str(static))
        self.assertEqual(self.events[0].param('DTto').data, folder._spec.data)

        scripted = self.templates / 'scripted "path".templatescriptd'
        self.compile(scripted / 'Contents/Resources/Scripts/main.scpt', 'return {"scripted", 42}')
        info = self.app.inspect_automation_script(scripted.name, kind='template', support_dir=self.support)
        self.assertEqual(info['handlers'], ['run'])
        self.assertFalse(info['interactive_ui'])
        result = self.app.instantiate_template(scripted.name, to=folder, support_dir=self.support)
        self.assertEqual(result, dict(kind='scripted_template', record=None, script_result=['scripted', 42]))
        self.assertEqual(len(self.events), 1)


if __name__ == '__main__':
    unittest.main()
