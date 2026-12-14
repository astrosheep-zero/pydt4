import unittest
import inspect
from typing import Any, get_type_hints
import sys
import subprocess
import ctypes as C
import plistlib
import tempfile
import os
import time
from unittest.mock import Mock, patch
from contextlib import contextmanager
from pathlib import Path
from datetime import datetime, timezone
import pydt4
from pydt4 import (
    DEVONthink, Database, Record, RecordList, Reminder, TagGroup, ElementArray,
    AppleEventError, AppleEventPermissionError, AppleEventTimeoutError,
    AppleEventObjectNotFoundError, load_script_suite,
)
from pydt4.sdef import COMMANDS, CLASSES, ENUMERATIONS
from pydt4.aevent import *
from pydt4.objc import (_cs, autorelease_pool, nsstr, pystr, nsdata_to_bytes,
                       nsdate_to_datetime, nsurl_to_path, datetime_to_nsdate)

class Tests(unittest.TestCase):
    def test_package_import_is_lazy_and_preserves_public_exports(self):
        program = '''
import sys
import pydt4
assert not any(name.startswith('pydt4.') for name in sys.modules)
assert set(dir(pydt4)) == set(pydt4.__all__)
assert pydt4.__version__ == '0.2.0'
assert pydt4.item_link('AB12-CD34') == 'x-devonthink-item://AB12-CD34'
assert 'pydt4.objc' not in sys.modules
assert not hasattr(pydt4, 'some_unknown_export')
assert 'pydt4.objc' not in sys.modules
namespace = {}
exec('from pydt4 import *', namespace)
assert set(namespace) - {'__builtins__'} == set(pydt4.__all__)
assert 'pydt4.objc' in sys.modules
assert namespace['DEVONthink'] is pydt4.DEVONthink
'''
        subprocess.run([sys.executable, '-c', program], cwd=Path(__file__).resolve().parents[1], check=True)

    def test_carbon_list_count_failure_preserves_items(self):
        self.assertIs(_cs.AECountItems.restype, C.c_int16)
        self.assertIs(_cs.AEGetNthPtr.restype, C.c_int16)
        values = ['abc🚀', 3, [True, None]]
        desc = pack(values)
        with patch.object(_cs, 'AECountItems', return_value=-1700) as count:
            self.assertEqual(unpack(desc), values)
        self.assertGreaterEqual(count.call_count, 1)
        self.assertEqual(unpack(pack([])), [])

    def test_window_bounds_are_lazy_readable_and_writable(self):
        from pydt4 import ThinkWindow, DocumentWindow, ViewerWindow

        rectangle = [10, 20, 300, 400]
        updated = [15, 25, 350, 450]
        for window_type in (ThinkWindow, DocumentWindow, ViewerWindow):
            with self.subTest(window_type=window_type.__name__):
                bridge = Mock()
                bridge.get.return_value = rectangle
                spec = index_spec('cwin', 1)
                window = window_type(bridge, spec)
                self.assertIs(window_type.bounds, ThinkWindow.bounds)
                self.assertEqual(bridge.mock_calls, [])

                self.assertEqual(window.bounds, rectangle)
                bridge.get.assert_called_once()
                read_spec = bridge.get.call_args.args[0].coerce('reco')
                self.assertEqual(unpack(read_spec.keyword('seld')), EnumValue('pbnd'))
                self.assertEqual(read_spec.keyword('from').data, spec.data)

                window.bounds = updated
                bridge.set.assert_called_once()
                write_spec, value = bridge.set.call_args.args
                write_spec = write_spec.coerce('reco')
                self.assertEqual(unpack(write_spec.keyword('seld')), EnumValue('pbnd'))
                self.assertEqual(write_spec.keyword('from').data, spec.data)
                self.assertEqual(value, updated)

    def test_domain_events_and_dynamic_suite(self):
        events=[]
        root=index_spec('DTrc',7)
        def sender(event, timeout):
            events.append(event)
            reply=factory('appleEventWithEventClass:eventID:targetDescriptor:returnID:transactionID:',fourcc('aevt'),fourcc('ansr'),factory('nullDescriptor').ptr,-1,0,argtypes=(C.c_uint32,C.c_uint32,C.c_void_p,C.c_int16,C.c_int32))
            event_id=uncode(int.from_bytes(event.attribute('evid').data,sys.byteorder))
            if event_id=='getd':
                spec=event.param('----').coerce('reco')
                selected=unpack(spec.keyword('seld'))
                if selected==EnumValue('DTro'): value=root
                elif selected==EnumValue('DTri'):
                    parent=spec.keyword('from').coerce('reco')
                    value=['rich one','rich two'] if parent.keyword('seld').type==fourcc('abso') else 'rich text'
                else: value=['one','two']
                reply.put_param('----',pack(value))
            elif event_id=='cnte':
                reply.put_param('----',pack(2))
            return reply
        app=DEVONthink(sender=sender, terminology='dt3')
        db=app.databases[0]
        self.assertIsInstance(db,Database)
        records=db.contents
        record=records[0]
        self.assertEqual(record.rich_text,'rich text')
        record.rich_text='changed'
        event=events[-1]
        self.assertEqual(uncode(int.from_bytes(event.attribute('evcl').data,sys.byteorder)),'core')
        self.assertEqual(uncode(int.from_bytes(event.attribute('evid').data,sys.byteorder)),'setd')
        self.assertEqual(unpack(event.param('----').coerce('reco').keyword('seld')),EnumValue('DTri'))
        self.assertEqual(unpack(event.param('data')),'changed')
        self.assertIsInstance(db.tag_groups,ElementArray)
        self.assertIsInstance(db.tag_groups[0],TagGroup)
        self.assertEqual(db.tag_groups._want,'DTta')
        self.assertIsInstance(app.selected_records[0],Record)
        self.assertEqual(app.selected_records._want,'DTsd')
        app.search('query',in_=db)
        self.assertEqual(uncode(int.from_bytes(events[-1].attribute('evcl').data,sys.byteorder)),'DTpa')
        self.assertEqual(uncode(int.from_bytes(events[-1].attribute('evid').data,sys.byteorder)),'cd15')
        self.assertEqual(events[-1].param('DTin').type,fourcc('obj '))
        self.assertEqual(events[-1].param('DTin').data,root.data)
        app.search('query',in_=record)
        self.assertEqual(events[-1].param('DTin').data,record._spec.data)
        before=len(events)
        self.assertEqual(records['name'],['one','two'])
        self.assertEqual(len(events),before+1)
        parent=events[-1].param('----').coerce('reco').keyword('from').coerce('reco')
        self.assertEqual(unpack(parent.keyword('form')),EnumValue('indx'))
        self.assertEqual(parent.keyword('seld').data,fourcc('all ').to_bytes(4, sys.byteorder))
        before=len(events)
        self.assertEqual(records[['name','rich_text']],[{'name':'one','rich_text':'rich one'},{'name':'two','rich_text':'rich two'}])
        self.assertEqual(len(events),before+2)
        self.assertEqual(len(records),2)
        app.create_record_with({'name':'Note','type':'markdown','plain_text':'hello','content':'body 世界','zzzz':'custom'})
        created=events[-1].param('----')
        self.assertEqual(created.count,5)
        self.assertEqual(unpack(created.keyword('pnam')),'Note')
        self.assertEqual(unpack(created.keyword('DTty')),EnumValue('mkdn'))
        self.assertEqual(unpack(created.keyword('DTpl')),'hello')
        self.assertEqual(unpack(created.keyword('pcnt')),'body 世界')
        self.assertEqual(unpack(created.keyword('zzzz')),'custom')
        app.create_record_with({'plain text': 'spaced key'})
        self.assertEqual(unpack(events[-1].param('----').keyword('DTpl')), 'spaced key')

        suite={'Commands':{'novelCmd':{'AppleEventClassCode':'DTpa','AppleEventCode':'zz99','Arguments':{'someValue':{'AppleEventCode':'zzva'}}}},'Classes':{'NovelClass':{'AppleEventCode':'zzcl'}},'Enumerations':{'NovelEnum':{'Enumerators':{'Novel':'zzzz'}}}}
        try:
            with tempfile.TemporaryDirectory() as directory:
                path=Path(directory)/'test.scriptSuite'
                path.write_bytes(plistlib.dumps(suite))
                load_script_suite(path)
            self.assertEqual(CLASSES['NovelClass']['AppleEventCode'],'zzcl')
            self.assertEqual(ENUMERATIONS['NovelEnum']['Enumerators']['Novel'],'zzzz')
            with self.assertRaises(NotImplementedError):
                app.call_command('novel')  # Existing client retains its snapshot.
            extended = DEVONthink(sender=sender, terminology='dt3')
            for name in ('novel','novelCmd'):
                extended.call_command(name,'direct',some_value='argument')
                event=events[-1]
                self.assertEqual(uncode(int.from_bytes(event.attribute('evid').data,sys.byteorder)),'zz99')
                self.assertEqual(unpack(event.param('----')),'direct')
                self.assertEqual(unpack(event.param('zzva')),'argument')
        finally:
            COMMANDS.pop('novelCmd',None)
            CLASSES.pop('NovelClass',None)
            ENUMERATIONS.pop('NovelEnum',None)
    def test_roundtrip(self):
        mixed = [None, True, False, 0, -123, 2**40, 1.25, EnumValue('mkdn'), 'A' * 6000 + '前\0后🚀', [1, 'x'], {'k': 'v'}]
        for val in [None,True,False,42,-123,2**40,1.25,'hello 世界',b'\x00\xff',datetime(2024,1,2,tzinfo=timezone.utc),[1,'x'],{'pnam':'hi','a long key':42},EnumValue('mkdn'),mixed]:
            with self.subTest(value=val): self.assertEqual(unpack(pack(val)),val)
    def test_spec(self):
        d=prop_spec('pnam',all_spec('DTrc'))
        self.assertEqual(d.type,fourcc('obj '))
        r=d.coerce('reco')
        self.assertEqual(unpack(r.keyword('want')),EnumValue('prop'))
        parent=r.keyword('from').coerce('reco')
        self.assertEqual(unpack(parent.keyword('form')),EnumValue('indx'))
        self.assertEqual(parent.keyword('seld').data,fourcc('all ').to_bytes(4, sys.byteorder))
        self.assertIsInstance(unpack(index_spec('DTta',1)),TagGroup)

    def test_unpack_reminder_property_specifier(self):
        app = DEVONthink(sender=Mock(), terminology='dt4')
        reminder = unpack(prop_spec('DTrm', id_spec('DTrc', 42)), app._bridge)
        self.assertIsInstance(reminder, Reminder)
        self.assertIs(reminder._bridge, app._bridge)

    def test_insertion_loc(self):
        self.assertIn('insertion_loc', pydt4.__all__)
        with autorelease_pool():
            spec = prop_spec('ctxt', index_spec('cowi', 1))
            for obj, args, position in ((spec, (), 'end '), (spec, ('after',), 'afte'),
                                        (pydt4.AEObject(None, spec), ('befo',), 'befo')):
                with self.subTest(obj=type(obj).__name__, position=position):
                    location = pydt4.insertion_loc(obj, *args)
                    self.assertIsInstance(location, AEDescriptor)
                    self.assertEqual(location.type, fourcc('insl'))
                    fields = location.coerce('reco')
                    anchor = fields.keyword('kobj')
                    self.assertEqual(anchor.type, fourcc('obj '))
                    self.assertEqual(anchor.data, spec.data)
                    pos = fields.keyword('kpos')
                    self.assertEqual(pos.type, fourcc('enum'))
                    self.assertEqual(unpack(pos), EnumValue(position))
            for bad in ('xxxx', 'middle'):
                with self.assertRaises(ValueError): pydt4.insertion_loc(spec, bad)

    def test_insertion_loc_failed_coercion(self):
        with autorelease_pool():
            anchor = index_spec('DTrc', 1)
            with patch.object(AEDescriptor, 'coerce', return_value=None):
                with self.assertRaisesRegex(ValueError, '^Could not coerce insertion location$'):
                    pydt4.insertion_loc(anchor)

    def test_make_passes_insertion_loc_and_decodes_missing_result(self):
        with autorelease_pool():
            reply = factory('appleEventWithEventClass:eventID:targetDescriptor:returnID:transactionID:',
                            fourcc('aevt'), fourcc('ansr'), factory('nullDescriptor').ptr, -1, 0,
                            argtypes=(C.c_uint32, C.c_uint32, C.c_void_p, C.c_int16, C.c_int32))
            reply.put_param('----', AEDescriptor.raw('msng', b''))
            sender = Mock(return_value=reply)
            app = DEVONthink(terminology='dt4', sender=sender)
            location = pydt4.insertion_loc(prop_spec('ctxt', index_spec('cowi', 1)))
            self.assertIsNone(app.make('paragraph', at=location, with_data='Inserted text'))
            sender.assert_called_once()
            event = sender.call_args.args[0]
            self.assertEqual(unpack(event.attribute('evcl')), EnumValue('core'))
            self.assertEqual(unpack(event.attribute('evid')), EnumValue('crel'))
            self.assertEqual(unpack(event.param('kocl')), EnumValue('cpar'))
            self.assertEqual(event.param('insh').type, fourcc('insl'))
            self.assertEqual(event.param('insh').data, location.data)
            self.assertEqual(unpack(event.param('data')), 'Inserted text')
            self.assertEqual(get_type_hints(app.make)['return'], pydt4.AEObject | None)

    def test_error(self):
        def make_sender(code, msg=None):
            def sender(e, t):
                reply=factory('appleEventWithEventClass:eventID:targetDescriptor:returnID:transactionID:',fourcc('aevt'),fourcc('ansr'),factory('nullDescriptor').ptr,-1,0,argtypes=(C.c_uint32,C.c_uint32,C.c_void_p,C.c_int16,C.c_int32))
                reply.put_param('errn',pack(code))
                if msg is not None: reply.put_param('errs',pack(msg))
                return reply
            return sender
        with self.assertRaises(AppleEventError) as cm:
            DEVONthink(sender=make_sender(-1708, 'bad'))._bridge.get(prop_spec('pnam'))
        self.assertEqual(cm.exception.code, -1708)
        self.assertEqual(cm.exception.symbol, 'errAEEventNotHandled')
        self.assertIn('errAEEventNotHandled: bad', str(cm.exception))

        with self.assertRaises(PermissionError) as cm:
            DEVONthink(sender=make_sender(-1743))._bridge.get(prop_spec('pnam'))
        self.assertIsInstance(cm.exception, AppleEventPermissionError)
        self.assertEqual(cm.exception.symbol, 'errAEEventNotPermitted')
        self.assertIn('Automation', str(cm.exception))

        with self.assertRaises(LookupError) as cm:
            DEVONthink(sender=make_sender(-1728))._bridge.get(prop_spec('pnam'))
        self.assertIsInstance(cm.exception, AppleEventObjectNotFoundError)
        self.assertEqual(cm.exception.symbol, 'errAENoSuchObject')
        self.assertIn('run-time resolution error', str(cm.exception))
        self.assertIsNone(DEVONthink(sender=make_sender(-1728)).get_record_with_uuid('x'))

        with self.assertRaises(TimeoutError) as cm:
            DEVONthink(sender=make_sender(-1712))._bridge.get(prop_spec('pnam'))
        self.assertIsInstance(cm.exception, AppleEventTimeoutError)
        self.assertEqual(cm.exception.symbol, 'errAETimeout')

    def test_strings_paths_and_records(self):
        with autorelease_pool():
            self.assertEqual(pystr(nsstr('前\0后')), '前\0后')
            self.assertEqual(unpack(pack('前\0后')), '前\0后')
            self.assertIsNone(pystr(None))
            self.assertIsNone(nsdata_to_bytes(None))
            self.assertIsNone(nsdate_to_datetime(None))
            self.assertIsNone(nsurl_to_path(None))
            path = Path('/tmp/中文 a#%.txt')
            descriptor = pack(path)
            self.assertEqual(descriptor.type, fourcc('furl'))
            self.assertEqual(unpack(descriptor), str(path))
            for value in ({'name':'foo','year':2026}, {'中文abcd':1}, {'usrf':'value'}, {}):
                d = pack(value)
                self.assertEqual(unpack(d), value)
                if value: self.assertIsNotNone(d.keyword('usrf'))
            d = pack(AERecord({'pnam':'hi'}))
            self.assertEqual(unpack(d.keyword('pnam')), 'hi')
            self.assertIsNone(d.keyword('usrf'))
            d = pack(AERecord({'usrf':'literal'}))
            self.assertEqual(unpack(d), {'usrf':'literal'})

    def test_dates_match_foundation(self):
        original = os.environ.get('TZ')
        try:
            for zone in ('Asia/Shanghai', 'America/New_York'):
                os.environ['TZ'] = zone
                time.tzset()
                for value in (datetime(2024,1,2,12,34,56), datetime(2024,7,2,12,34,56,tzinfo=timezone.utc)):
                    with self.subTest(zone=zone, value=value), autorelease_pool():
                        actual = pack(value)
                        expected = factory('descriptorWithDate:', datetime_to_nsdate(value), argtypes=(C.c_void_p,))
                        self.assertEqual(actual.data, expected.data)
                        self.assertEqual(unpack(actual), value.astimezone(timezone.utc))
        finally:
            if original is None: os.environ.pop('TZ', None)
            else: os.environ['TZ'] = original
            time.tzset()

    def test_whose_specifiers(self):
        with autorelease_pool():
            self.assertEqual(examined_spec().type, fourcc('exmn'))
            prop = examined_prop_spec('pnam')
            self.assertEqual(prop.coerce('reco').keyword('from').type, fourcc('exmn'))
            comparison = cmp_spec('=   ', prop, 'hello')
            self.assertEqual(comparison.type, fourcc('cmpd'))
            fields = comparison.coerce('reco')
            self.assertEqual(unpack(fields.keyword('relo')), EnumValue('=   '))
            self.assertEqual(unpack(fields.keyword('obj2')), 'hello')
            logic = logic_spec('AND ', [comparison])
            self.assertEqual(logic.type, fourcc('logi'))
            self.assertEqual(unpack(logic.coerce('reco').keyword('logc')), EnumValue('AND '))
            selection = whose_spec('DTrc', logic).coerce('reco')
            self.assertEqual(unpack(selection.keyword('form')), EnumValue('test'))
            self.assertEqual(selection.keyword('seld').type, fourcc('logi'))

    def test_transport_lifecycle_and_detached(self):
        import pydt4.aevent as ae
        from pydt4.models import AEObject
        from pydt4.objc import send as real_send
        events = []
        @contextmanager
        def pool():
            events.append('enter')
            with autorelease_pool():
                try: yield
                finally: events.append('exit')
        def sender(event, timeout):
            self.assertEqual(events, ['enter'])
            reply = factory('appleEventWithEventClass:eventID:targetDescriptor:returnID:transactionID:',fourcc('aevt'),fourcc('ansr'),factory('nullDescriptor').ptr,-1,0,argtypes=(C.c_uint32,C.c_uint32,C.c_void_p,C.c_int16,C.c_int32))
            reply.put_param('errn',pack(-1708))
            reply.put_param('errs',pack(123))
            return reply
        with patch.object(ae, 'autorelease_pool', pool):
            with self.assertRaises(AppleEventError) as cm:
                AEBridge(sender=sender).event('core','getd')
        self.assertIn('123', str(cm.exception))
        self.assertEqual(events, ['enter','exit'])
        def mock_send(obj, selector, *args, **kwargs):
            if selector == 'sendEventWithOptions:timeout:error:':
                self.assertEqual(args[0], 0x23)
                return None
            return real_send(obj, selector, *args, **kwargs)
        with autorelease_pool(), patch.object(ae, 'send', mock_send), patch.object(ae, 'osstatus_info', side_effect=AssertionError('unexpected OSStatus lookup')):
            with self.assertRaises(AppleEventError) as cm:
                AEBridge().send_event(factory('nullDescriptor'))
            self.assertEqual(cm.exception.message, 'Apple Event send failed without NSError')
            self.assertIsNone(cm.exception.symbol)
        detached = AEObject(None, None)
        for operation in (lambda: detached._get('pnam'), lambda: detached._set('pnam', 'x')):
            with self.assertRaisesRegex(RuntimeError, 'Detached AEObject has no AEBridge'): operation()

    def test_text_storage_relationships(self):
        from pydt4 import AEObject, AEProp, TextStorage, SmartGroup, ThinkTab, ThinkWindow, DocumentWindow, ViewerWindow
        from pydt4.models import object_for_spec

        events = []
        def sender(event, timeout):
            events.append(event)
            request = event.param('----').coerce('reco')
            code = unpack(request.keyword('seld')).code
            reply = factory('appleEventWithEventClass:eventID:targetDescriptor:returnID:transactionID:', fourcc('aevt'), fourcc('ansr'), factory('nullDescriptor').ptr, -1, 0, argtypes=(C.c_uint32, C.c_uint32, C.c_void_p, C.c_int16, C.c_int32))
            reply.put_param('----', index_spec(code, 1))
            return reply

        self.assertTrue(issubclass(TextStorage, AEObject))
        app = DEVONthink(sender=sender)
        self.assertEqual(events, [])
        for owner in (Record, SmartGroup, ThinkTab, ThinkWindow, DocumentWindow, ViewerWindow):
            before = len(events)
            obj = owner(app._bridge, index_spec('DTrc', 1))
            self.assertEqual(len(events), before)
            names = ('text_storage',) if issubclass(owner, Record) else ('text_storage', 'selected_text')
            for name in names:
                code = 'ctxt' if name == 'text_storage' else 'subs'
                descriptor = getattr(owner, name)
                self.assertIs(type(descriptor), AEProp)
                self.assertEqual(descriptor.code, code)
                self.assertEqual(owner._properties[name], code)
                before = len(events)
                value = getattr(obj, name)
                self.assertIsInstance(value, TextStorage)
                self.assertIs(value._bridge, app._bridge)
                self.assertEqual(len(events), before + 1)
        self.assertFalse(hasattr(Record, 'selected_text'))
        for code in ('subs', 'ctxt'):
            self.assertIsInstance(object_for_spec(None, index_spec(code, 1)), TextStorage)

    def test_static_descriptors_and_collections(self):
        from pydt4 import AEReadOnly, AEProp, AEElements, SmartGroup, ViewerWindow, DocumentWindow, ThinkWindow
        from pydt4.models import object_for_spec
        self.assertIsInstance(Record.__dict__['name'], AEProp)
        self.assertIsInstance(Record.__dict__['uuid'], AEReadOnly)
        self.assertIsInstance(Record.__dict__['children'], AEElements)
        self.assertEqual(SmartGroup._properties['name'], 'pnam')
        self.assertEqual(SmartGroup._properties['search_term'], 'DTqt')
        self.assertEqual(ThinkWindow.current_tab.code, 'cutb')
        self.assertEqual(DocumentWindow.record.code, 'DTrc')
        self.assertEqual(ViewerWindow.search_query.code, 'DTss')
        for code, cls in [('DTic', Record), ('DToc', Record), ('DTow', Record), ('brws', ViewerWindow), ('cowi', DocumentWindow)]:
            self.assertIsInstance(object_for_spec(None, index_spec(code, 1)), cls)
        rec = Record(None, index_spec('DTrc', 1))
        with self.assertRaisesRegex(AttributeError, 'Read-only Apple Event property'):
            rec.uuid = 'no'
        class Bridge:
            def __init__(self): self.counts = 0; self.gets = 0; self.values = []
            def count(self, *args): self.counts += 1; return 2
            def get(self, spec):
                self.gets += 1
                result = self.values.pop(0)
                if isinstance(result, Exception): raise result
                return result
        bridge = Bridge()
        with self.assertWarns(DeprecationWarning):
            records = Database(bridge, None).records
        self.assertEqual(len(list(records)), 2)
        self.assertEqual((bridge.counts, bridge.gets), (1, 0))
        filtered = records.whose(Record.unread == True)
        self.assertEqual(len(list(filtered)), 2)
        self.assertIsInstance(filtered[0], Record)
        self.assertEqual((bridge.counts, bridge.gets), (2, 0))
        for value, expected in [(None, []), ('hello', ['hello']), (['a', 'b'], ['a', 'b'])]:
            bridge.values = [value]
            self.assertEqual(records['name'], expected)
        bridge.values = [['a', 'b'], ['x']]
        with self.assertRaises(ValueError): records[['name', 'uuid']]
        self.assertEqual(records[[]], [])
        bridge.values = [None, None]
        self.assertEqual(records[['name', 'uuid']], [])
        self.assertEqual(records._want, 'DTrc')
        self.assertEqual(rec.incoming_references._want, 'DTic')
        self.assertEqual(rec.outgoing_references._want, 'DToc')

    def test_public_enum_terminology(self):
        from pydt4 import resolve_enum
        cases = [
            ('ReminderSchedule', 'once', 'rds1'),
            ('ReminderAlarm', 'alert', 'ra27'),
            ('CompareType', 'data comparison', 'ptp0'),
            ('CompareType', 'tags comparison', 'ptp1'),
            ('RuleEvent', 'open externally event', 'rv06'),
            ('CompareType', 'DATA-comparison', 'ptp0'),
            ('ReminderSchedule', 'one_shot_reminder', 'rds1'),
            ('ReminderSchedule', 'rds1', 'rds1'),
            ('ReminderSchedule', 'RDS-1', 'rds1'),
        ]
        for enum, name, code in cases:
            with self.subTest(enum=enum, name=name):
                self.assertEqual(resolve_enum(enum, name), EnumValue(code))
        for value in ('', 'not a schedule'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                resolve_enum('ReminderSchedule', value)
        with self.assertRaises(ValueError):
            resolve_enum('DataType', '')
        value = EnumValue('rds1')
        self.assertIs(resolve_enum('ReminderSchedule', value), value)

    def test_empty_collections_validate_base_container(self):
        events = []
        missing = False
        def sender(event, timeout):
            spec = event.param('----')
            events.append(spec.data)
            reply = factory('appleEventWithEventClass:eventID:targetDescriptor:returnID:transactionID:', fourcc('aevt'), fourcc('ansr'), factory('nullDescriptor').ptr, -1, 0, argtypes=(C.c_uint32, C.c_uint32, C.c_void_p, C.c_int16, C.c_int32))
            if len(events) % 2 or missing:
                reply.put_param('errn', pack(-1728))
                reply.put_param('errs', pack('query missing' if len(events) % 2 else 'container missing'))
            else:
                reply.put_param('----', spec)
            return reply

        app = DEVONthink(sender=sender)
        for container in (app.databases[0], app.databases[0].contents[0]):
            records = container.contents if isinstance(container, Database) else container.children
            filtered = records.whose(Record.name == 'absent')
            for operation in (lambda: records['name'], lambda: filtered['name']):
                for missing in (False, True):
                    with self.subTest(container=type(container).__name__, operation=operation, missing=missing):
                        events.clear()
                        if missing:
                            with self.assertRaises(AppleEventObjectNotFoundError) as cm: operation()
                            self.assertIn('query missing', cm.exception.message)
                        else:
                            self.assertEqual(operation(), [])
                        self.assertEqual(len(events), 2)
                        self.assertEqual(events[1], container._spec.data)

    def test_filter_and_enum(self):
        from pydt4 import resolve_enum, AEFilter
        from pydt4.sdef import ENUMERATIONS
        for enum, value in [('DataType', 'formatted_note'), ('DataType', 'FORMATTEDNOTE'), ('DataType', 'markdown'), ('SearchCompare', 'no_case'), ('ConvertType', 'web_archive'), ('ConvertType', 'single_page_pdf'), ('ConvertType', 'pdf_without_annotations')]:
            self.assertIsInstance(resolve_enum(enum, value), EnumValue)
        with self.assertRaises(ValueError): resolve_enum('DataType', 'nonsense')
        with self.assertRaises(ValueError): resolve_enum('DataType', 42)
        val = resolve_enum('DataType', 'markdown')
        self.assertIs(resolve_enum('DataType', val), val)
        class Bridge:
            def __init__(self): self.values = []; self.specs = []
            def get(self, spec):
                self.specs.append(spec)
                result = self.values.pop(0)
                if isinstance(result, Exception): raise result
                return result
        bridge = Bridge(); records = Database(bridge, None).contents
        f = (Record.unread == True) & Record.name.contains('x') | ~(Record.type != 'markdown')
        self.assertIsInstance(f, AEFilter)
        self.assertEqual((Record.unread & ~Record.state).desc.data, ((Record.unread == True) & ~(Record.state == True)).desc.data)
        self.assertEqual(records.whose(Record.unread)._selection.data, records.whose(Record.unread == True)._selection.data)
        for misuse in (lambda: f and f, lambda: Record.name & f):
            with self.assertRaises(TypeError): misuse()
        filtered = records.whose(f)
        selection = filtered._selection.coerce('reco')
        self.assertEqual(unpack(selection.keyword('form')), EnumValue('test'))
        self.assertEqual(selection.keyword('seld').type, fourcc('logi'))
        self.assertEqual(unpack((Record.type == 'formatted_note').desc.coerce('reco').keyword('obj2')), resolve_enum('DataType', 'formatted_note'))
        for predicate, op in [(Record.name.contains('a'), 'cont'), (Record.name.begins_with('a'), 'bgwt'), (Record.name.ends_with('a'), 'ends')]:
            self.assertEqual(unpack(predicate.desc.coerce('reco').keyword('relo')), EnumValue(op))
        bridge.values = ['one', [{'ID  ': 10, 'pnam': 'a', 'UUID': 'x'}, {'ID  ': 11, 'pnam': 'b', 'UUID': 'y'}]]
        self.assertEqual(filtered['name'], ['one'])
        self.assertEqual(filtered[['name', 'uuid']], [{'name': 'a', 'uuid': 'x'}, {'name': 'b', 'uuid': 'y'}])
        self.assertEqual(unpack(bridge.specs[-1].param('seld')), EnumValue('pALL'))
        bridge.values = [[{'ID  ': 12, 'UUID': 'z'}], 'body']
        self.assertEqual(filtered[['uuid', 'plain_text']], [{'uuid': 'z', 'plain_text': 'body'}])
        owner = bridge.specs[-1].param('from')
        self.assertEqual((unpack(owner.param('form')), unpack(owner.param('seld'))), (EnumValue('ID  '), 12))
        self.assertNotEqual(owner.param('from').data, filtered._selection.data)
        self.assertEqual(list(records.whose(Record.name.contains('x').desc)._selection.coerce('reco').keyword('seld').data) != [], True)

    def test_compare_comparison_enum(self):
        events = []
        def sender(event, timeout):
            events.append(event)
            return factory('appleEventWithEventClass:eventID:targetDescriptor:returnID:transactionID:', fourcc('aevt'), fourcc('ansr'), factory('nullDescriptor').ptr, -1, 0, argtypes=(C.c_uint32,C.c_uint32,C.c_void_p,C.c_int16,C.c_int32))
        app = DEVONthink(sender=sender)
        record = Record(app._bridge, index_spec('DTrc', 7))
        for comparison in ('CompareTags', 'ptp1', None):
            with self.subTest(comparison=comparison):
                app.compare(record=record, content='content', to='destination', comparison=comparison)
                event = events[-1]
                self.assertEqual(uncode(int.from_bytes(event.attribute('evid').data, sys.byteorder)), 'cd14')
                self.assertEqual(event.param('DTrc').data, record._spec.data)
                self.assertEqual(unpack(event.param('DTcn')), 'content')
                self.assertEqual(unpack(event.param('DTto')), 'destination')
                if comparison is None:
                    self.assertIsNone(event.param('DTcp'))
                else:
                    self.assertEqual(unpack(event.param('DTcp')), EnumValue('ptp1'))
        before = len(events)
        with self.assertRaises(ValueError):
            app.compare(comparison='invalid')
        self.assertEqual(len(events), before)

    def test_named_commands_and_record_methods(self):
        from pydt4 import resolve_enum
        events = []
        root = index_spec('DTrc', 7)
        def sender(event, timeout):
            events.append(event)
            reply = factory('appleEventWithEventClass:eventID:targetDescriptor:returnID:transactionID:', fourcc('aevt'), fourcc('ansr'), factory('nullDescriptor').ptr, -1, 0, argtypes=(C.c_uint32,C.c_uint32,C.c_void_p,C.c_int16,C.c_int32))
            if uncode(int.from_bytes(event.attribute('evid').data, sys.byteorder)) == 'getd': reply.put_param('----', root)
            return reply
        app = DEVONthink(sender=sender); db = app.databases[0]; rec = db.contents[0]; dest = db.contents[1]
        for call, fields in [(lambda: app.consolidate(rec), ['DTrc']), (lambda: app.deconsolidate(rec, to='/tmp'), ['DTrc', 'DTto']), (lambda: app.compress_database(db, '/tmp'), ['DTkb', 'DTto']), (lambda: app.classify(rec, in_=db), ['DTrc', 'DTin']), (lambda: app.delete(rec, in_=dest), ['DTrc', 'DTin']), (lambda: rec.delete(), ['DTrc']), (lambda: rec.move(dest, from_=dest), ['DTrc', 'DTto', 'DTfr']), (lambda: rec.duplicate(dest), ['DTrc', 'DTto']), (lambda: rec.replicate(dest), ['DTrc', 'DTto'])]:
            call(); event = events[-1]
            self.assertIsNone(event.param('----'))
            for field in fields: self.assertIsNotNone(event.param(field))
        db.create_record_with({'type': 'formatted_note', 'name': 'test'})
        event = events[-1]
        self.assertEqual(event.param('DTin').data, root.data)
        self.assertEqual(unpack(event.param('----').keyword('DTty')), resolve_enum('DataType', 'formatted_note'))
        app.search('x', comparison='no_case')
        self.assertEqual(unpack(events[-1].param('DTcp')), resolve_enum('SearchCompare', 'no_case'))
        with self.assertRaises(ValueError): app.create_record_with({'type':'invalid'})
        with self.assertRaises(TypeError): app.call_command('search', 'x', bogus=None)
        with self.assertRaises(TypeError): app.classify(rec, to=dest)

    def test_path_command_boundaries(self):
        events = []
        def sender(event, timeout):
            events.append(event)
            return factory('appleEventWithEventClass:eventID:targetDescriptor:returnID:transactionID:', fourcc('aevt'), fourcc('ansr'), factory('nullDescriptor').ptr, -1, 0, argtypes=(C.c_uint32, C.c_uint32, C.c_void_p, C.c_int16, C.c_int32))
        app = DEVONthink(sender=sender, terminology='dt3')
        db = app.databases[0]
        rec = db.contents[0]
        cases = [
            ('cd20', '----', None, lambda p: app.create_database(p)),
            ('cd21', '----', None, lambda p: app.open_database(p)),
            ('cd01', '----', None, lambda p: app.import_path(p, from_='source', name='name', placeholders={'key': 'value'}, to=rec, type='markdown')),
            ('cd45', '----', None, lambda p: app.index_path(p, to=rec, type='markdown')),
            ('cd04', 'DTto', 'DTrc', lambda p: app.export(rec, p)),
            ('cd98', 'DTto', 'DTrc', lambda p: app.deconsolidate(rec, to=p)),
            ('cd88', 'DTto', 'DTkb', lambda p: app.compress_database(db, p)),
        ]
        for code, field, target, call in cases:
            with self.subTest(command=code):
                for path in ('/tmp/example', Path('/tmp/example')):
                    call(path)
                    event = events[-1]
                    self.assertEqual(uncode(int.from_bytes(event.attribute('evcl').data, sys.byteorder)), 'DTpa')
                    self.assertEqual(uncode(int.from_bytes(event.attribute('evid').data, sys.byteorder)), code)
                    self.assertEqual(event.param(field).type, fourcc('utxt'))
                    self.assertEqual(unpack(event.param(field)), '/tmp/example')
                    if target:
                        self.assertIsNone(event.param('----'))
                        self.assertEqual(event.param(target).data, (db if target == 'DTkb' else rec)._spec.data)
                    if code == 'cd01':
                        self.assertEqual(unpack(event.param('DTfr')), 'source')
                        self.assertEqual(unpack(event.param('pnam')), 'name')
                        self.assertIsNotNone(event.param('DTph'))
                    if code in ('cd01', 'cd45'):
                        self.assertEqual(event.param('DTto').data, rec._spec.data)
                        self.assertEqual(unpack(event.param('DTty')), EnumValue('mkdn'))
                count = len(events)
                for invalid in (42, b'/tmp/example', object()):
                    with self.assertRaises(TypeError): call(invalid)
                    self.assertEqual(len(events), count)
        for call in (app.import_path, app.index_path):
            call(path=Path('/tmp/example'), type=EnumValue('mkdn'))
            self.assertEqual(unpack(events[-1].param('DTty')), EnumValue('mkdn'))
            count = len(events)
            with self.assertRaises(ValueError): call(path='/tmp/example', type='invalid')
            self.assertEqual(len(events), count)
        for call in (app.open_database, app.create_database):
            call(path=Path('/tmp/example'))
            self.assertEqual(unpack(events[-1].param('----')), '/tmp/example')
        app.deconsolidate(rec)
        self.assertIsNone(events[-1].param('DTto'))

    def test_remaining_command_signatures(self):
        from pydt4.models import ThinkWindow
        expected = {
            'get_record_with_uuid': {'uuid': str, 'in_': Database | None, 'return': Record | None},
            'get_record_at': {'location': str, 'in_': Database | None, 'return': Record | None},
            'create_location': {'location': str, 'in_': Database | None, 'return': Record},
            'get_database_with_uuid': {'uuid': str, 'return': Database | None},
            'get_database_with_id': {'id_': int, 'return': Database | None},
            'get_rich_text_of': {'source': str, 'base_url': str | None, 'return': str},
            'get_text_of': {'source': str, 'return': str},
            'do_javascript': {'code': str, 'in_': ThinkWindow | None, 'return': str},
        }
        for name, hints in expected.items():
            with self.subTest(name=name):
                method = getattr(DEVONthink, name)
                self.assertEqual(get_type_hints(method), hints)
                params = list(inspect.signature(method).parameters.values())[1:]
                self.assertIs(params[0].default, inspect.Parameter.empty)
                for param in params[1:]: self.assertIsNone(param.default)
        self.assertEqual(get_type_hints(DEVONthink.convert)['record'], Record | list[Record])
        self.assertIs(get_type_hints(DEVONthink.convert)['return'], Record)
        for name, result in [('verify_database', int), ('optimize_database', bool),
                             ('consolidate', bool), ('deconsolidate', bool),
                             ('compress_database', bool), ('synchronize', bool)]:
            self.assertIs(get_type_hints(getattr(DEVONthink, name))['return'], result)

    def test_remaining_commands_event_contract(self):
        events = []
        def sender(event, timeout):
            events.append(event)
            return factory('appleEventWithEventClass:eventID:targetDescriptor:returnID:transactionID:', fourcc('aevt'), fourcc('ansr'), factory('nullDescriptor').ptr, -1, 0, argtypes=(C.c_uint32,C.c_uint32,C.c_void_p,C.c_int16,C.c_int32))
        app = DEVONthink(sender=sender)
        db, rec, window = app.databases[0], app.databases[0].contents[0], app.think_windows[0]
        cases = [
            (lambda: app.get_record_with_uuid('uuid'), 'getRecordWithUUID', 'uuid', {}, []),
            (lambda: app.get_record_with_uuid('uuid', in_=db), 'getRecordWithUUID', 'uuid', {'in_': db}, ['DTin']),
            (lambda: app.get_record_at('/path', in_=db), 'getRecordAtLocation', '/path', {'in_': db}, ['DTin']),
            (lambda: app.create_location('/path', in_=db), 'createLocation', '/path', {'in_': db}, ['DTin']),
            (lambda: app.get_database_with_uuid('uuid'), 'getDatabaseWithUUID', 'uuid', {}, []),
            (lambda: app.get_database_with_id(42), 'getDatabaseWithID', 42, {}, []),
            (lambda: app.get_rich_text_of('<p>x</p>', base_url='https://example.com'), 'getRichText', '<p>x</p>', {'base_url': 'https://example.com'}, ['DTbU']),
            (lambda: app.get_text_of('<p>x</p>'), 'getText', '<p>x</p>', {}, []),
            (lambda: app.do_javascript('1+1', in_=window), 'doJavaScript', '1+1', {'in_': window}, ['DTin']),
            (lambda: app.convert([rec, rec]), 'convert', None, {'record': [rec, rec]}, ['DTrc']),
            (lambda: app.synchronize(), 'synchronize', None, {}, []),
            (lambda: app.synchronize(record=rec), 'synchronize', None, {'record': rec}, ['DTrc']),
            (lambda: app.synchronize(database=db), 'synchronize', None, {'database': db}, ['DTkb']),
        ]
        for call, command, direct, kwargs, fields in cases:
            with self.subTest(command=command, fields=fields):
                result = call()
                if command.startswith('get'): self.assertIsNone(result)  # null reply is a miss
                actual = events[-1]
                app.call_command(command, direct, **kwargs)
                expected = events[-1]
                for attribute in ('evcl', 'evid'):
                    self.assertEqual((actual.attribute(attribute).type, actual.attribute(attribute).data),
                                     (expected.attribute(attribute).type, expected.attribute(attribute).data))
                for field in ['----', 'DTin', 'DTbU', 'DTrc', 'DTkb']:
                    a, b = actual.param(field), expected.param(field)
                    self.assertEqual(None if a is None else (a.type, a.data),
                                     None if b is None else (b.type, b.data))
                    if field in fields: self.assertIsNotNone(a)
        count = len(events)
        with self.assertRaises(ValueError): app.synchronize(record=rec, database=db)
        self.assertEqual(len(events), count)

# Frozen from DEVONthink 3.9.18's installed scriptSuite. These are dictionary
# facts, not introspected wrapper signatures; tests still run without the app.
# Each parameter is (scriptSuite name, Cocoa type, optional).
DICTIONARY_SIGNATURES = {
    'addDownloadCmd': ('NSNumber<Bool>', [('direct', 'NSString', False), ('automatic', 'NSNumber<Bool>', True), ('password', 'NSString', True), ('referrer', 'NSString', True), ('user', 'NSString', True)]),
    'addItemToReadingListCmd': ('NSNumber<Bool>', [('record', 'DTRecord', True), ('title', 'NSString', True), ('url', 'NSString', True)]),
    'addMetadataCmd': ('NSNumber<Bool>', [('direct', 'NSObject', False), ('for', 'NSString', False), ('to', 'DTRecord', False)]),
    'addRowCmd': ('NSNumber<Bool>', [('cells', 'NSArray', True)]),
    'classifyCmd': ('NSArray', [('comparison', 'NSNumber<CompareType>', True), ('in', 'DTDatabase', True), ('record', 'DTRecord', False)]),
    'compressDatabaseCmd': ('NSNumber<Bool>', [('database', 'DTDatabase', False), ('to', 'NSString', False)]),
    'consolidateCmd': ('NSNumber<Bool>', [('record', 'DTRecord', False)]),
    'convertCmd': ('DTRecord', [('in', 'DTRecord', True), ('record', 'DTRecord', False), ('to', 'NSNumber<ConvertType>', True)]),
    'convertFeedCmd': ('NSString', [('direct', 'NSString', False), ('baseURL', 'NSString', True)]),
    'createCmd': ('DTRecord', [('direct', 'NSDictionary', False), ('in', 'DTRecord', True)]),
    'createDatabaseCmd': ('DTDatabase', [('direct', 'NSString', False)]),
    'createFormattedNoteCmd': ('DTRecord', [('direct', 'NSString', False), ('agent', 'NSString', True), ('in', 'DTRecord', True), ('name', 'NSString', True), ('readability', 'NSNumber<Bool>', True), ('referrer', 'NSString', True), ('source', 'NSString', True)]),
    'createLocationCmd': ('DTRecord', [('direct', 'NSString', False), ('in', 'DTDatabase', True)]),
    'createMarkdownCmd': ('DTRecord', [('direct', 'NSString', False), ('agent', 'NSString', True), ('in', 'DTRecord', True), ('name', 'NSString', True), ('readability', 'NSNumber<Bool>', True), ('referrer', 'NSString', True)]),
    'createPDFDocumentCmd': ('DTRecord', [('direct', 'NSString', False), ('agent', 'NSString', True), ('in', 'DTRecord', True), ('name', 'NSString', True), ('paginated', 'NSNumber<Bool>', True), ('readability', 'NSNumber<Bool>', True), ('referrer', 'NSString', True), ('width', 'NSNumber', True)]),
    'createThumbnailCmd': ('NSNumber<Bool>', [('for', 'DTRecord', False)]),
    'createWebDocumentCmd': ('DTRecord', [('direct', 'NSString', False), ('agent', 'NSString', True), ('in', 'DTRecord', True), ('name', 'NSString', True), ('readability', 'NSNumber<Bool>', True), ('referrer', 'NSString', True)]),
    'deconsolidateCmd': ('NSNumber<Bool>', [('record', 'DTRecord', False), ('to', 'NSString', True)]),
    'deleteCmd': ('NSNumber<Bool>', [('in', 'DTRecord', True), ('record', 'DTRecord', False)]),
    'deleteRowCmd': ('NSNumber<Bool>', [('position', 'NSNumber<Int>', False)]),
    'deleteThumbnailCmd': ('NSNumber<Bool>', [('of', 'DTRecord', False)]),
    'deleteWorkspaceCmd': ('NSNumber<Bool>', [('direct', 'NSString', False)]),
    'doJavaScriptCmd': ('NSString', [('direct', 'NSString', False), ('in', 'ThinkWindow', True)]),
    'downloadCmd': ('NSData<Binary>', [('direct', 'NSString', False), ('agent', 'NSString', True), ('method', 'NSString', True), ('password', 'NSString', True), ('post', 'NSDictionary', True), ('referrer', 'NSString', True), ('user', 'NSString', True)]),
    'downloadHtmlCmd': ('NSString', [('direct', 'NSString', False), ('agent', 'NSString', True), ('encoding', 'NSString', True), ('method', 'NSString', True), ('password', 'NSString', True), ('post', 'NSDictionary', True), ('referrer', 'NSString', True), ('user', 'NSString', True)]),
    'downloadJsonCmd': ('NSDictionary', [('direct', 'NSString', False), ('agent', 'NSString', True), ('method', 'NSString', True), ('password', 'NSString', True), ('post', 'NSDictionary', True), ('referrer', 'NSString', True), ('user', 'NSString', True)]),
    'duplicateCmd': ('DTRecord', [('record', 'DTRecord', False), ('to', 'DTRecord', False)]),
    'enterNameCmd': ('NSString', [('direct', 'NSString', True), ('defaultAnswer', 'NSString', True), ('info', 'NSString', True)]),
    'enterUserPasswordCmd': ('NSDictionary', [('direct', 'NSString', True)]),
    'existsCommentCmd': ('NSNumber<Bool>', [('direct', 'NSString', False), ('in', 'DTDatabase', True)]),
    'existsFileCmd': ('NSNumber<Bool>', [('direct', 'NSString', False), ('in', 'DTDatabase', True)]),
    'existsLocationCmd': ('NSNumber<Bool>', [('direct', 'NSString', False), ('in', 'DTDatabase', True)]),
    'existsPathCmd': ('NSNumber<Bool>', [('direct', 'NSString', False), ('in', 'DTDatabase', True)]),
    'existsUrlCmd': ('NSNumber<Bool>', [('direct', 'NSString', False), ('in', 'DTDatabase', True)]),
    'exportCmd': ('NSString', [('record', 'DTRecord', False), ('to', 'NSString', False)]),
    'exportTagsCmd': ('NSNumber<Bool>', [('record', 'DTRecord', False)]),
    'exportWebsiteCmd': ('NSString', [('encoding', 'NSString', True), ('entities', 'NSNumber<Bool>', True), ('indexPages', 'NSNumber<Bool>', True), ('record', 'DTRecord', False), ('template', 'NSString', True), ('to', 'NSString', False)]),
    'findTagsCmd': ('NSArray', [('direct', 'NSArray', True), ('any', 'NSNumber<Bool>', True), ('in', 'DTDatabase', True)]),
    'getCellCmd': ('NSString', [('column', 'NSNumber<Int>', False), ('row', 'NSNumber<Int>', False)]),
    'getDataCmd': ('NSData<Binary>', [('direct', 'NSString', False), ('from', 'ThinkTab', True)]),
    'getDatabaseWithIDCmd': ('DTDatabase', [('direct', 'NSNumber<Int>', False)]),
    'getDatabaseWithUUIDCmd': ('DTDatabase', [('direct', 'NSString', False)]),
    'getFaviconCmd': ('NSString', [('direct', 'NSString', False), ('baseURL', 'NSString', True)]),
    'getFeedsCmd': ('NSArray', [('direct', 'NSString', False), ('baseURL', 'NSString', True)]),
    'getFramesCmd': ('NSArray', [('direct', 'NSString', False), ('baseURL', 'NSString', True)]),
    'getImagesCmd': ('NSArray', [('direct', 'NSString', False), ('baseURL', 'NSString', True), ('type', 'NSString', True)]),
    'getKeywordsCmd': ('NSArray', [('barcodes', 'NSNumber<Bool>', True), ('existingTags', 'NSNumber<Bool>', True), ('hashTags', 'NSNumber<Bool>', True), ('imageTags', 'NSNumber<Bool>', True), ('record', 'DTRecord', False)]),
    'getLinksCmd': ('NSArray', [('direct', 'NSString', False), ('baseURL', 'NSString', True), ('containing', 'NSString', True), ('type', 'NSString', True)]),
    'getMetadataCmd': ('NSObject', [('defaultValue', 'NSObject', True), ('for', 'NSString', False), ('from', 'DTRecord', False)]),
    'getObjectsCmd': ('NSArray', [('direct', 'NSString', False), ('baseURL', 'NSString', True), ('type', 'NSString', True)]),
    'getRecordAtLocationCmd': ('DTRecord', [('direct', 'NSString', False), ('in', 'DTDatabase', True)]),
    'getRecordWithIDCmd': ('DTRecord', [('direct', 'NSNumber<Int>', False), ('in', 'DTDatabase', True)]),
    'getRecordWithUUIDCmd': ('DTRecord', [('direct', 'NSString', False), ('in', 'DTDatabase', True)]),
    'getRichTextCmd': ('ExtendedText.NSTextStorage', [('direct', 'NSString', False), ('baseURL', 'NSString', True)]),
    'getSheetsAndScriptsCmd': ('NSArray', [('direct', 'NSString', False), ('baseURL', 'NSString', True), ('type', 'NSString', True)]),
    'getTextCmd': ('NSString', [('direct', 'NSString', False)]),
    'getTitleCmd': ('NSString', [('direct', 'NSString', False)]),
    'getWordsCmd': ('NSArray', [('record', 'DTRecord', False), ('sorting', 'NSNumber<WordsSorting>', True)]),
    'hideProgressCmd': ('NSNumber<Bool>', []),
    'importCmd': ('DTRecord', [('direct', 'NSString', False), ('from', 'NSString', True), ('name', 'NSString', True), ('placeholders', 'NSDictionary', True), ('to', 'DTRecord', True), ('type', 'NSNumber', True)]),
    'importTemplateCmd': ('DTRecord', [('direct', 'NSString', False), ('to', 'DTRecord', True)]),
    'indexCmd': ('DTRecord', [('direct', 'NSString', False), ('to', 'DTRecord', True), ('type', 'NSNumber', True)]),
    'loadWorkspaceCmd': ('NSNumber<Bool>', [('direct', 'NSString', False)]),
    'logCmd': ('NSNumber<Bool>', [('direct', 'NSString', True), ('info', 'NSString', True), ('record', 'DTRecord', True)]),
    'lookupCommentCmd': ('NSArray', [('direct', 'NSString', False), ('in', 'DTDatabase', True)]),
    'lookupFileCmd': ('NSArray', [('direct', 'NSString', False), ('in', 'DTDatabase', True)]),
    'lookupPathCmd': ('NSArray', [('direct', 'NSString', False), ('in', 'DTDatabase', True)]),
    'lookupUrlCmd': ('NSArray', [('direct', 'NSString', False), ('in', 'DTDatabase', True)]),
    'mergeCmd': ('DTRecord', [('in', 'DTRecord', True), ('records', 'NSArray', False)]),
    'moveCmd': ('DTRecord', [('from', 'DTRecord', True), ('record', 'DTRecord', False), ('to', 'DTRecord', False)]),
    'openDatabaseCmd': ('DTDatabase', [('direct', 'NSString', False)]),
    'openTabCmd': ('ThinkTab', [('in', 'ThinkWindow', True), ('record', 'DTRecord', True), ('referrer', 'NSString', True), ('url', 'NSString', True)]),
    'openWindowCmd': ('ThinkWindow', [('force', 'NSNumber<Bool>', True), ('record', 'DTRecord', False)]),
    'optimizeDatabaseCmd': ('NSNumber<Bool>', [('database', 'DTDatabase', False)]),
    'pasteCmd': ('DTRecord', [('to', 'DTRecord', True)]),
    'performRuleCmd': ('NSNumber<Bool>', [('name', 'NSString', True), ('record', 'DTRecord', True), ('trigger', 'NSNumber<RuleEvent>', True)]),
    'refreshRecordCmd': ('NSNumber<Bool>', [('record', 'DTRecord', False)]),
    'replicateCmd': ('DTRecord', [('record', 'DTRecord', False), ('to', 'DTRecord', False)]),
    'saveWorkspaceCmd': ('NSNumber<Bool>', [('direct', 'NSString', False)]),
    'searchCmd': ('NSArray', [('direct', 'NSString', True), ('comparison', 'NSNumber<SearchCompare>', True), ('excludeSubgroups', 'NSNumber<Bool>', True), ('in', 'DTRecord', True)]),
    'selectGroupCmd': ('NSObject', [('direct', 'NSString', True), ('buttons', 'NSArray', True), ('for', 'DTDatabase', True), ('name', 'NSNumber<Bool>', True), ('tags', 'NSNumber<Bool>', True)]),
    'setCellCmd': ('NSNumber<Bool>', [('column', 'NSNumber<Int>', False), ('row', 'NSNumber<Int>', False), ('to', 'NSString', False)]),
    'showProgressCmd': ('NSNumber<Bool>', [('direct', 'NSString', False), ('cancelBtn', 'NSNumber<Bool>', True), ('steps', 'NSNumber', True)]),
    'similarCmd': ('NSArray', [('comparison', 'NSNumber<CompareType>', True), ('content', 'NSString', True), ('record', 'DTRecord', True), ('to', 'DTDatabase', True)]),
    'startDownloadsCmd': ('NSNumber<Bool>', []),
    'stepProgressCmd': ('NSNumber<Bool>', [('direct', 'NSString', True)]),
    'stopDownloadsCmd': ('NSNumber<Bool>', []),
    'summarizeHighlightsCmd': ('DTRecord', [('in', 'DTRecord', True), ('records', 'NSArray', False), ('to', 'NSNumber<SummaryType>', False)]),
    'summarizeMentionsCmd': ('DTRecord', [('in', 'DTRecord', True), ('records', 'NSArray', False), ('to', 'NSNumber<SummaryType>', False)]),
    'synchronizeCmd': ('NSNumber<Bool>', [('database', 'DTDatabase', True), ('record', 'DTRecord', True)]),
    'updateThumbnailCmd': ('NSNumber<Bool>', [('of', 'DTRecord', False)]),
    'verifyDataIntegrityCmd': ('NSNumber<Int>', [('database', 'DTDatabase', False)]),
    'verifyDatabaseCmd': ('NSNumber<Int>', [('database', 'DTDatabase', False)]),
}

# Public compatibility names are intentionally not aliases of normalized names.
METHOD_EXCEPTIONS = {
    'createCmd': 'create_record_with', 'similarCmd': 'compare',
    'importCmd': 'import_path', 'indexCmd': 'index_path',
    'getRecordAtLocationCmd': 'get_record_at', 'getRichTextCmd': 'get_rich_text_of',
    'getTextCmd': 'get_text_of', 'doJavaScriptCmd': 'do_javascript',
}
DIRECT_NAMES = {
    key + 'Cmd': name
    for name, keys in {
        'url': 'addDownload createFormattedNote createMarkdown createPDFDocument createWebDocument download downloadHtml downloadJson existsUrl getData lookupUrl',
        'value': 'addMetadata', 'properties': 'create',
        'path': 'createDatabase openDatabase import importTemplate index existsPath lookupPath',
        'location': 'createLocation existsLocation getRecordAtLocation',
        'name': 'deleteWorkspace loadWorkspace saveWorkspace', 'code': 'doJavaScript',
        'title': 'enterName selectGroup showProgress', 'info': 'enterUserPassword stepProgress',
        'comment': 'existsComment lookupComment', 'filename': 'existsFile lookupFile',
        'tags': 'findTags', 'id_': 'getDatabaseWithID getRecordWithID',
        'uuid': 'getDatabaseWithUUID getRecordWithUUID',
        'source': 'convertFeed getFavicon getFeeds getFrames getImages getLinks getObjects getRichText getSheetsAndScripts getText getTitle',
        'path_or_action': 'log', 'query': 'search',
    }.items() for key in keys.split()
}
# The original 29 interfaces retain their positional calling convention.
LEGACY_POSITIONALS = {
    'searchCmd': 'query in_ comparison exclude_subgroups',
    'createCmd': 'properties in_', 'classifyCmd': 'record', 'deleteCmd': 'record',
    'moveCmd': 'record to', 'duplicateCmd': 'record to', 'replicateCmd': 'record to',
    'convertCmd': 'record', 'consolidateCmd': 'record', 'deconsolidateCmd': 'record',
    'compressDatabaseCmd': 'database to', 'mergeCmd': 'records in_',
    'similarCmd': 'record content to comparison', 'exportCmd': 'record to',
    'verifyDatabaseCmd': 'database', 'optimizeDatabaseCmd': 'database',
    'synchronizeCmd': 'record database', 'getRecordWithUUIDCmd': 'uuid in_',
    'getRecordAtLocationCmd': 'location in_', 'getDatabaseWithUUIDCmd': 'uuid',
    'getDatabaseWithIDCmd': 'id_', 'createLocationCmd': 'location in_',
    'importCmd': 'path', 'indexCmd': 'path', 'getRichTextCmd': 'source base_url',
    'getTextCmd': 'source', 'openDatabaseCmd': 'path', 'createDatabaseCmd': 'path',
    'doJavaScriptCmd': 'code in_',
}
PATH_FIELDS = {
    (key + 'Cmd', field)
    for field, keys in {
        'direct': 'createDatabase openDatabase import index importTemplate existsPath existsUrl lookupPath lookupUrl log',
        'to': 'export deconsolidate compressDatabase exportWebsite',
        'template': 'exportWebsite',
    }.items() for key in keys.split()
}


def method_name(key):
    from pydt4.models import snake
    return METHOD_EXCEPTIONS.get(key, snake(key[:-3]))


def parameter_name(key, field):
    import keyword
    from pydt4.models import snake
    if field == 'direct': return DIRECT_NAMES[key]
    name = snake(field)
    return name + '_' if keyword.iskeyword(name) else name


def enum_domain(key, field, cocoa_type):
    # The obsolete import/index type parameters keep their established conversion.
    if key in ('importCmd', 'indexCmd') and field == 'type': return 'DataType'
    domain = cocoa_type.removeprefix('NSNumber<').removesuffix('>')
    return domain if domain in ENUMERATIONS else None


def dictionary_type(cocoa_type):
    from pydt4 import ThinkTab, ThinkWindow
    return {'NSString': str, 'NSNumber<Bool>': bool, 'NSNumber<Int>': int,
            'NSNumber': int | float, 'DTRecord': Record, 'DTDatabase': Database,
            'ThinkTab': ThinkTab, 'ThinkWindow': ThinkWindow, 'NSObject': Any,
            'NSDictionary': dict[str, Any], 'NSArray': list[Any],
            'NSData<Binary>': bytes, 'ExtendedText.NSTextStorage': str}[cocoa_type]


def parameter_type(key, field, cocoa_type, optional):
    if (key, field) in PATH_FIELDS:
        result = str | Path
    elif enum_domain(key, field, cocoa_type):
        result = str | EnumValue
    elif field == 'column':
        # scriptTerminology explicitly allows a name as well as a numeric index.
        result = int | str
    elif field == 'records':
        result = list[Record]
    elif field == 'record' and key in ('convertCmd', 'deleteCmd', 'moveCmd', 'duplicateCmd', 'replicateCmd'):
        result = Record | list[Record]
    elif field == 'in' and key in ('createCmd', 'searchCmd'):
        result = Record | Database
    elif field == 'buttons' or (key == 'findTagsCmd' and field == 'direct'):
        result = list[str]
    else:
        result = dictionary_type(cocoa_type)
    # Any already includes missing values. Preserve search's required query and
    # False default (the dictionary itself makes its direct query optional).
    if optional and result is not Any and (key, field) not in (
            ('searchCmd', 'direct'), ('searchCmd', 'excludeSubgroups')):
        result = result | None
    return result


def result_type(key, cocoa_type):
    if key == 'selectGroupCmd': return Record | dict[str, Any] | None
    if key == 'enterUserPasswordCmd': return dict[str, Any] | None
    if cocoa_type == 'NSArray':
        if key == 'getFeedsCmd': return list[dict[str, Any]]
        if key.startswith(('getFrames', 'getImages', 'getKeywords', 'getLinks', 'getObjects', 'getSheetsAndScripts', 'getWords')):
            return list[str]
        if key in {'searchCmd', 'classifyCmd', 'similarCmd', 'findTagsCmd', 'lookupCommentCmd',
                   'lookupFileCmd', 'lookupPathCmd', 'lookupUrlCmd'}:
            return RecordList
        return list[Record]
    if key in {'getRecordWithUUIDCmd', 'getRecordAtLocationCmd', 'getRecordWithIDCmd',
               'getDatabaseWithUUIDCmd', 'getDatabaseWithIDCmd'}:
        return dictionary_type(cocoa_type) | None
    return dictionary_type(cocoa_type)


class CommandContractTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.reply_value = None
        def sender(event, timeout):
            self.events.append(event)
            reply = factory('appleEventWithEventClass:eventID:targetDescriptor:returnID:transactionID:',
                            fourcc('aevt'), fourcc('ansr'), factory('nullDescriptor').ptr, -1, 0,
                            argtypes=(C.c_uint32, C.c_uint32, C.c_void_p, C.c_int16, C.c_int32))
            reply.put_param('----', pack(self.reply_value))
            return reply
        # Every call, including UI/mutation/download commands, uses this sender.
        self.app = DEVONthink(sender=sender, terminology='dt3')
        self.record = self.app.databases[0].contents[0]
        self.database = self.app.databases[0]

    def test_download_decodes_native_wildcard_binary(self):
        for payload in (b'Pydt4\x00binary\xff\x80\x00', b''):
            with self.subTest(payload=payload):
                self.reply_value = AEDescriptor.raw('****', payload)
                result = self.app.download('http://127.0.0.1/payload.bin')
                self.assertIsInstance(result, bytes)
                self.assertEqual(result, payload)

    def test_download_preserves_other_native_results(self):
        for value in (b'\x00\xff', None, EnumValue('msng'), 'not binary', [1, 'text']):
            with self.subTest(value=value):
                self.reply_value = value
                self.assertEqual(self.app.download('http://127.0.0.1/payload.bin'), value)
        self.reply_value = AEDescriptor.raw('zzzz', b'\x00\xff')
        result = self.app.download('http://127.0.0.1/payload.bin')
        self.assertIsInstance(result, AEDescriptor)
        self.assertEqual(result.type, fourcc('zzzz'))
        self.assertEqual(result.data, b'\x00\xff')
        self.reply_value = index_spec('DTrc', 3)
        result = self.app.download('http://127.0.0.1/payload.bin')
        self.assertIsInstance(result, Record)
        self.assertEqual(result._spec.data, self.reply_value.data)

    def test_wildcard_decoding_stays_at_download_boundary(self):
        self.reply_value = AEDescriptor.raw('****', b'\x00\xff')
        self.assertIs(unpack(self.reply_value), self.reply_value)
        for call in (lambda: self.app.call_command('download', 'http://127.0.0.1/payload.bin'),
                     lambda: self.app.get_data('http://127.0.0.1/payload.bin')):
            result = call()
            self.assertIsInstance(result, AEDescriptor)
            self.assertEqual(result.type, fourcc('****'))
            self.assertEqual(result.data, b'\x00\xff')

    def test_93_static_wrappers_cover_the_dictionary(self):
        import ast
        from pydt4 import models
        from pydt4.sdef import DT4_COMMAND_METHODS, EXTENSION_COMMAND_METHODS
        self.assertEqual(len(COMMANDS), 93)
        self.assertEqual(set(COMMANDS), set(DICTIONARY_SIGNATURES))
        self.assertEqual(len(LEGACY_POSITIONALS), 29)
        names = {key: method_name(key) for key in COMMANDS}
        self.assertEqual(len(set(names.values())), 93)
        tree = ast.parse(inspect.getsource(models))
        cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == 'DEVONthink')
        methods = {node.name: node for node in cls.body if isinstance(node, ast.FunctionDef)}
        calls = {name: [node for node in ast.walk(method) if isinstance(node, ast.Call)
                       and isinstance(node.func, ast.Attribute) and node.func.attr in ('_command', '_find')]
                 for name, method in methods.items()}
        present_dt4 = set(DT4_COMMAND_METHODS) & methods.keys()
        self.assertEqual({name for name, dispatches in calls.items() if dispatches},
                         set(names.values()) | set(EXTENSION_COMMAND_METHODS) | present_dt4 | {'call_command', '_find'})
        for key, name in names.items():
            with self.subTest(command=key, wrapper=name):
                self.assertIn(name, methods)
                self.assertTrue(inspect.isfunction(DEVONthink.__dict__[name]))
                self.assertEqual(len(calls[name]), 1)
                self.assertEqual(calls[name][0].args[0].value, key[:-3])
                hints = get_type_hints(DEVONthink.__dict__[name])
                self.assertIn('return', hints)
                self.assertEqual(set(hints), set(inspect.signature(DEVONthink.__dict__[name]).parameters) - {'self'} | {'return'})

    def test_installed_dictionary_matches_frozen_contracts(self):
        import json
        import subprocess
        resources = Path('/Applications/DEVONthink 3.app/Contents/Resources')
        if not resources.is_dir(): self.skipTest('Installed dictionary unavailable; frozen 93-command tests still run')
        def load(name):
            data = (resources / name).read_bytes()
            try: return plistlib.loads(data)
            except plistlib.InvalidFileException:
                return json.loads(subprocess.run(['plutil', '-convert', 'json', '-o', '-', str(resources / name)],
                                                 check=True, capture_output=True).stdout)
        suite = load('DEVONthink 3.scriptSuite')
        terminology = load('DEVONthink 3.scriptTerminology')
        self.assertEqual(set(suite['Commands']), set(DICTIONARY_SIGNATURES))
        self.assertEqual(set(terminology['Commands']), set(DICTIONARY_SIGNATURES))
        for key, info in suite['Commands'].items():
            with self.subTest(command=key):
                params = []
                if 'UnnamedArgument' in info:
                    direct = info['UnnamedArgument']
                    params.append(('direct', direct['Type'], direct['Optional'].lower() == 'yes'))
                params.extend((field, arg['Type'], arg['Optional'].lower() == 'yes')
                              for field, arg in sorted(info.get('Arguments', {}).items()))
                self.assertEqual(DICTIONARY_SIGNATURES[key], (info['Type'], params))
                self.assertEqual(COMMANDS[key]['AppleEventClassCode'], info['AppleEventClassCode'])
                self.assertEqual(COMMANDS[key]['AppleEventCode'], info['AppleEventCode'])
                self.assertEqual({field: arg['AppleEventCode'] for field, arg in COMMANDS[key].get('Arguments', {}).items()},
                                 {field: arg['AppleEventCode'] for field, arg in info.get('Arguments', {}).items()})
        for name, info in suite['Enumerations'].items():
            self.assertEqual(ENUMERATIONS[name], info)
        # Pin the terminology refinements used above (not guessed from Cocoa).
        for key in ('getCellCmd', 'setCellCmd'):
            self.assertIn('name of the column', terminology['Commands'][key]['Arguments']['column']['Description'])
        self.assertIn('dictionary', terminology['Commands']['selectGroupCmd']['Description'])
        self.assertIn('Dictionaries contain', terminology['Commands']['getFeedsCmd']['Description'])

    def sample(self, key, field, cocoa_type):
        domain = enum_domain(key, field, cocoa_type)
        if domain: return next(iter(ENUMERATIONS[domain]['Enumerators']))
        if (key, field) in PATH_FIELDS: return Path('/tmp/中文 a#%.txt')
        if key == 'createCmd' and field == 'direct':
            return {'name': 'Note 世界', 'type': 'markdown', 'plain_text': 'body', 'content': 'content'}
        if field == 'records': return [self.record, self.record]
        if field == 'buttons': return ['Cancel', 'Select']
        if key == 'findTagsCmd' and field == 'direct': return ['tag 世界', 'second']
        if field == 'column': return 'Title'
        if cocoa_type == 'DTRecord': return self.record
        if cocoa_type == 'DTDatabase': return self.database
        if cocoa_type == 'ThinkWindow': return self.app.think_windows[0]
        if cocoa_type == 'ThinkTab': return self.app.think_windows[0].tabs[0]
        if cocoa_type == 'NSNumber<Bool>': return False
        if cocoa_type == 'NSNumber<Int>': return 2
        if cocoa_type == 'NSNumber': return 12.5
        if cocoa_type == 'NSArray': return ['cell 世界', 0, False]
        if cocoa_type in ('NSDictionary', 'NSObject'): return {'key': ['value 世界', 0, False]}
        return field + ' 世界'

    def raw_values(self, key, values):
        raw = {}
        for field, cocoa_type, _ in DICTIONARY_SIGNATURES[key][1]:
            name = parameter_name(key, field)
            if name not in values: continue
            value = values[name]
            if value is not None:
                if (key, field) in PATH_FIELDS: value = str(value)
                domain = enum_domain(key, field, cocoa_type)
                if domain and not isinstance(value, EnumValue):
                    enumerators = ENUMERATIONS[domain]['Enumerators']
                    value = EnumValue(enumerators.get(value, value))
                if key == 'createCmd' and field == 'direct':
                    value = AERecord({'pnam': value['name'], 'DTty': EnumValue('mkdn'),
                                      'DTpl': value['plain_text'], 'pcnt': value['content']})
            raw['direct' if field == 'direct' else name] = value
        if key == 'searchCmd': raw.setdefault('exclude_subgroups', False)
        return raw

    def invoke(self, key, values):
        kwargs = dict(values)
        direct_name = DIRECT_NAMES.get(key)
        args = [kwargs.pop(direct_name)] if direct_name in kwargs else []
        return getattr(self.app, method_name(key))(*args, **kwargs)

    def assert_event(self, key, values):
        before = len(self.events)
        actual_result = self.invoke(key, values)
        self.assertEqual(len(self.events), before + 1)
        actual = self.events[-1]
        expected_result = self.app.call_command(key, **self.raw_values(key, values))
        expected = self.events[-1]
        a_result, b_result = pack(actual_result), pack(expected_result)
        self.assertEqual((a_result.type, a_result.data), (b_result.type, b_result.data))
        if isinstance(expected_result, list) and result_type(key, DICTIONARY_SIGNATURES[key][0]) is RecordList:
            self.assertIs(type(actual_result), RecordList)
        else:
            self.assertIs(type(actual_result), type(expected_result))
        self.assertEqual(actual.count, expected.count)
        for attr, dictionary_key in [('evcl', 'AppleEventClassCode'), ('evid', 'AppleEventCode')]:
            self.assertEqual(unpack(actual.attribute(attr)), unpack(expected.attribute(attr)))
            self.assertEqual(uncode(int.from_bytes(actual.attribute(attr).data, sys.byteorder)), COMMANDS[key][dictionary_key])
        for field in ['----'] + [arg['AppleEventCode'] for arg in COMMANDS[key].get('Arguments', {}).values()]:
            a, b = actual.param(field), expected.param(field)
            self.assertEqual(None if a is None else (a.type, a.data), None if b is None else (b.type, b.data), field)
        return actual

    def check_command(self, key):
        cocoa_result, fields = DICTIONARY_SIGNATURES[key]
        method = getattr(DEVONthink, method_name(key))
        # Check the declaration itself: get_type_hints infers Optional for None defaults on 3.10.
        signature, hints = inspect.signature(method), inspect.get_annotations(method, eval_str=True)
        sheet_target = {'target'} if key in {'getCellCmd', 'setCellCmd', 'addRowCmd', 'deleteRowCmd'} else set()
        self.assertEqual(set(signature.parameters), {'self'} | {parameter_name(key, field) for field, _, _ in fields} | sheet_target)
        if sheet_target:
            from pydt4 import ThinkWindow, ThinkTab
            self.assertIs(signature.parameters['target'].default, None)
            self.assertIs(signature.parameters['target'].kind, inspect.Parameter.KEYWORD_ONLY)
            self.assertEqual(hints['target'], Record | ThinkWindow | ThinkTab | AEDescriptor | None)
        self.assertEqual(hints['return'], result_type(key, cocoa_result))
        positionals = LEGACY_POSITIONALS.get(key, DIRECT_NAMES.get(key, '')).split()
        self.assertEqual([name for name, param in signature.parameters.items()
                          if name != 'self' and param.kind == inspect.Parameter.POSITIONAL_OR_KEYWORD], positionals)
        required, optional = {}, {}
        for field, cocoa_type, is_optional in fields:
            name = parameter_name(key, field)
            param = signature.parameters[name]
            with self.subTest(parameter=name):
                self.assertEqual(hints[name], parameter_type(key, field, cocoa_type, is_optional))
                self.assertEqual(param.kind, inspect.Parameter.POSITIONAL_OR_KEYWORD if name in positionals else inspect.Parameter.KEYWORD_ONLY)
                if is_optional and (key, field) != ('searchCmd', 'direct'):
                    self.assertIs(param.default, False if (key, field) == ('searchCmd', 'excludeSubgroups') else None)
                    optional[name] = self.sample(key, field, cocoa_type)
                else:
                    self.assertIs(param.default, inspect.Parameter.empty)
                    required[name] = self.sample(key, field, cocoa_type)
        # The typed result goes through the same bridge decoder, not a second
        # wrapper-specific result implementation.
        result = hints['return']
        from pydt4 import ThinkTab, ThinkWindow
        if result in (Record, Database, ThinkTab, ThinkWindow):
            self.reply_value = index_spec({Record: 'DTrc', Database: 'DTkb', ThinkTab: 'thtb', ThinkWindow: 'thwi'}[result], 3)
        elif result in (RecordList, list[Record]): self.reply_value = [self.record]
        elif result == list[str]: self.reply_value = ['one', '世界']
        elif result == list[dict[str, Any]]: self.reply_value = [{'title': '世界'}]
        elif result == str: self.reply_value = 'result 世界'
        elif result == bytes: self.reply_value = b'\x00\xff'
        elif result == bool: self.reply_value = False
        elif result == int: self.reply_value = 0
        else: self.reply_value = {'result': ['世界', 0, False]}
        self.assert_event(key, required)
        # Supply each optional parameter independently, and together. This checks
        # omission, false values, direct optional objects, and every named code.
        for name, value in optional.items():
            with self.subTest(optional=name): self.assert_event(key, {**required, name: value})
            if isinstance(value, bool):
                with self.subTest(optional=name, value=True): self.assert_event(key, {**required, name: True})
            elif isinstance(value, (int, float)):
                with self.subTest(optional=name, value=0): self.assert_event(key, {**required, name: 0})
        full = {**required, **optional}
        if key == 'synchronizeCmd': full.pop('database', None)
        self.assert_event(key, full)
        omitted = {**required, **{name: None for name in optional if name != 'exclude_subgroups'}}
        self.assert_event(key, omitted)
        # Python's explicit signature rejects unknown/missing arguments before
        # reaching the sender, for every command (even zero-argument commands).
        before = len(self.events)
        with self.assertRaises(TypeError): self.invoke(key, {**full, 'unexpected_argument': None})
        for name in required:
            missing = dict(full); missing.pop(name)
            with self.subTest(missing=name), self.assertRaises(TypeError): self.invoke(key, missing)
        self.assertEqual(len(self.events), before)
        for field, cocoa_type, _ in fields:
            name = parameter_name(key, field)
            if (key, field) in PATH_FIELDS:
                for value in ('/tmp/中文 a#%.txt', Path('/tmp/中文 a#%.txt')):
                    with self.subTest(path=name, value=value):
                        event = self.assert_event(key, {**required, name: value})
                        code = '----' if field == 'direct' else COMMANDS[key]['Arguments'][field]['AppleEventCode']
                        self.assertEqual(event.param(code).type, fourcc('utxt'))
                        self.assertEqual(unpack(event.param(code)), str(value))
                before = len(self.events)
                for value in (42, b'/tmp/file', object()):
                    with self.subTest(invalid_path=name), self.assertRaises(TypeError):
                        self.invoke(key, {**required, name: value})
                self.assertEqual(len(self.events), before)
            domain = enum_domain(key, field, cocoa_type)
            if domain:
                for enum_name, code in ENUMERATIONS[domain]['Enumerators'].items():
                    for value in (enum_name, code, EnumValue(code)):
                        with self.subTest(enum=name, value=value): self.assert_event(key, {**required, name: value})
                before = len(self.events)
                foreign_code = next(code for info in ENUMERATIONS.values() for code in info['Enumerators'].values()
                                    if code not in ENUMERATIONS[domain]['Enumerators'].values())
                for value in ('invalid enum', EnumValue('zzzz'), EnumValue(foreign_code), 42):
                    with self.subTest(invalid_enum=name), self.assertRaises(ValueError):
                        self.invoke(key, {**required, name: value})
                self.assertEqual(len(self.events), before)


# Generate test *cases*, never production methods. unittest reports a separate
# deterministic event/signature test for each of the 93 dictionary commands.
def command_test(key):
    def test(self): self.check_command(key)
    return test


for _command_key in DICTIONARY_SIGNATURES:
    setattr(CommandContractTests, 'test_command_' + method_name(_command_key), command_test(_command_key))

if __name__=='__main__': unittest.main()
