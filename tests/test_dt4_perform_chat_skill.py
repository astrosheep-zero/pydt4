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

    def test_full_named_wire_and_reply(self):
        self.result = pack('skill reply')
        self.assertEqual(self.app.perform_chat_skill(name='', message='', record=[self.record],
            model='', engine='Claude'), 'skill reply')
        event = self.assert_wire('cdb7', {'name': 'pnam', 'message': 'DTrq', 'record': 'DTrc',
            'model': 'DTmd', 'engine': 'DTeg'})
        for code in ('pnam', 'DTrq', 'DTmd'):
            self.assertEqual(unpack(event.param(code)), '')
        self.assertEqual(event.param('DTrc').type, fourcc('list'))
        self.assertEqual(event.param('DTrc').item(1).data, self.record._spec.data)
        self.assertEqual(event.param('DTeg').type, fourcc('enum'))
        self.assertEqual(unpack(event.param('DTeg')), EnumValue('CLAU'))

    def test_defaults_missing_scalar_record_and_enum_forms(self):
        self.result = pack(EnumValue('msng'))
        self.assertIsNone(self.app.perform_chat_skill(name='skill'))
        self.assert_wire('cdb7', {'name': 'pnam'})
        for engine in ('CLAU', EnumValue('CLAU')):
            self.app.perform_chat_skill(name='skill', record=self.record, engine=engine)
            self.assertEqual(self.events[-1].param('DTrc').data, self.record._spec.data)
            self.assertEqual(unpack(self.events[-1].param('DTeg')), EnumValue('CLAU'))
        self.result = pack('')
        self.assertEqual(self.app.perform_chat_skill(name='skill', record=[]), '')
        self.assertEqual(unpack(self.events[-1].param('DTrc')), [])

    def test_required_keyword_dt3_and_wrong_enum_send_nothing(self):
        with self.assertRaises(TypeError):
            self.app.perform_chat_skill()
        for kwargs in ({'name': 'skill'}, {'name': 'skill', 'engine': 'Claude'}):
            with self.assertRaises(UnsupportedFeatureError):
                self.old.perform_chat_skill(**kwargs)
        with self.assertRaises(ValueError):
            self.app.perform_chat_skill(name='skill', engine='FluxPro')
        self.assertEqual(self.events, [])


if __name__ == "__main__":
    unittest.main()
