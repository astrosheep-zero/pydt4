"""Offline native-descriptor contract; never sends Apple Events to an app."""
import ctypes as C
import json
from pathlib import Path
import unittest

from pydt4 import DEVONthink, Record, UnsupportedFeatureError
from pydt4.aevent import AEDescriptor, EnumValue, factory, fourcc, id_spec, pack, unpack


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.result = pack(None)
        def sender(event, timeout):
            self.events.append(event)
            reply = factory('appleEventWithEventClass:eventID:targetDescriptor:returnID:transactionID:',
                fourcc('aevt'), fourcc('ansr'), factory('nullDescriptor').ptr, -1, 0,
                argtypes=(C.c_uint32, C.c_uint32, C.c_void_p, C.c_int16, C.c_int32))
            reply.put_param('----', self.result)
            return reply
        self.app = DEVONthink(terminology='dt4', sender=sender)
        self.old = DEVONthink(terminology='dt3', sender=sender)
        self.record = Record(self.app._bridge, id_spec('DTrc', 7))

    def assert_wire(self, event_id, parameters, *, direct=False):
        event = self.events[-1]
        source = json.loads((Path(__file__).resolve().parents[1] /
            'docs/compatibility/dictionaries.json').read_text())['dt4']['commands']['DTpa' + event_id]
        self.assertEqual(unpack(event.attribute('evcl')), EnumValue(source['event'][:4]))
        self.assertEqual(unpack(event.attribute('evid')), EnumValue(source['event'][4:]))
        self.assertEqual(source['direct'] is not None, direct)
        self.assertEqual(event.param('----') is not None, direct)
        self.assertEqual(event.count, len(parameters) + int(direct))
        for key, code in parameters.items():
            self.assertEqual(source['parameters'][key]['code'], code)
            self.assertIsNotNone(event.param(code))
        return event

    def test_all_named_fields_and_direct_text(self):
        self.result = pack('answer')
        self.assertEqual(self.app.get_chat_response_for_message('', record=[self.record], mode='vision',
            image=b'\x00\xff', url='', model='', role='system', engine='Claude', temperature=0.0,
            thinking=False, tool_calls=False, usage='cheapest', as_='JSON'), 'answer')
        event = self.assert_wire('cda2', {'record': 'DTrc', 'mode': 'DTmu', 'image': 'imaA',
            'url': 'pURL', 'model': 'DTmd', 'role': 'Drol', 'engine': 'DTeg', 'temperature': 'DTtm',
            'thinking': 'DTtn', 'toolcalls': 'DTtl', 'usage': 'DTug', 'filetype': 'fltp'}, direct=True)
        self.assertEqual(unpack(event.param('----')), '')
        self.assertEqual(event.param('DTrc').type, fourcc('list'))
        self.assertEqual(event.param('DTrc').item(1).data, self.record._spec.data)
        self.assertEqual(event.param('imaA').type, fourcc('tdta'))
        self.assertEqual(event.param('imaA').data, b'\x00\xff')
        for code, value in {'DTmu': 'vision', 'pURL': '', 'DTmd': '', 'Drol': 'system',
                'DTeg': EnumValue('CLAU'), 'DTtm': 0.0, 'DTtn': False, 'DTtl': False,
                'DTug': EnumValue('UgU0'), 'fltp': 'JSON'}.items():
            self.assertEqual(unpack(event.param(code)), value)
        self.assertEqual(event.param('DTeg').type, fourcc('enum'))
        self.assertEqual(event.param('DTug').type, fourcc('enum'))

    def test_dictionary_and_message_list_are_user_field_records(self):
        message = {'role': 'user', 'content': 'hello'}
        for direct in (message, [message], []):
            self.app.get_chat_response_for_message(direct, record=self.record)
            event = self.assert_wire('cda2', {'record': 'DTrc'}, direct=True)
            descriptor = event.param('----')
            self.assertEqual(unpack(descriptor), direct)
            self.assertEqual(descriptor.type, fourcc('reco' if isinstance(direct, dict) else 'list'))
            if direct:
                record = descriptor if isinstance(direct, dict) else descriptor.item(1)
                self.assertEqual(unpack(record.keyword('usrf')), ['role', 'user', 'content', 'hello'])
            self.assertEqual(event.param('DTrc').data, self.record._spec.data)

    def test_reply_shapes_omissions_and_enum_forms(self):
        for value in ('', [], {'reply': ['text', 0]}, b'%PDF-1.7\x00', EnumValue('msng'), None):
            self.result = AEDescriptor.raw('****', value) if isinstance(value, bytes) else pack(value)
            expected = None if isinstance(value, EnumValue) else value
            self.assertEqual(self.app.get_chat_response_for_message('question'), expected)
            self.assert_wire('cda2', {}, direct=True)
        for engine, usage in [('CLAU', 'UgU0'), (EnumValue('CLAU'), EnumValue('UgU0'))]:
            self.app.get_chat_response_for_message('question', engine=engine, usage=usage, record=[])
            self.assertEqual(unpack(self.events[-1].param('DTeg')), EnumValue('CLAU'))
            self.assertEqual(unpack(self.events[-1].param('DTug')), EnumValue('UgU0'))
            self.assertEqual(unpack(self.events[-1].param('DTrc')), [])

    def test_dt3_and_wrong_enum_send_nothing(self):
        for kwargs in ({}, {'engine': 'Claude', 'usage': 'best'}):
            with self.assertRaises(UnsupportedFeatureError):
                self.old.get_chat_response_for_message('question', **kwargs)
        with self.assertRaises(ValueError):
            self.app.get_chat_response_for_message('question', engine='FluxPro')
        with self.assertRaises(ValueError):
            self.app.get_chat_response_for_message('question', usage=EnumValue('CLAU'))
        self.assertEqual(self.events, [])


if __name__ == "__main__":
    unittest.main()
