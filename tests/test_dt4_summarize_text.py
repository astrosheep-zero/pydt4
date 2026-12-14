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

    def test_case_sensitive_event_and_summary_style_domain(self):
        self.result = pack('summary')
        for style in ('key points summary', 'SfKy', EnumValue('SfKy')):
            self.assertEqual(self.app.summarize_text('', as_=style), 'summary')
            event = self.assert_wire('cdB0', {'as': 'fltp'}, direct=True)
            self.assertEqual(unpack(event.param('----')), '')
            self.assertEqual(event.param('fltp').type, fourcc('enum'))
            self.assertEqual(unpack(event.param('fltp')), EnumValue('SfKy'))

    def test_omitted_style_empty_and_missing_replies(self):
        for value, expected in [('', ''), (EnumValue('msng'), None), (None, None)]:
            self.result = pack(value)
            self.assertEqual(self.app.summarize_text('source', as_=None), expected)
            self.assert_wire('cdB0', {}, direct=True)

    def test_dt3_and_wrong_enum_send_nothing(self):
        for kwargs in ({}, {'as_': 'key points summary'}):
            with self.assertRaises(UnsupportedFeatureError):
                self.old.summarize_text('source', **kwargs)
        with self.assertRaises(ValueError):
            self.app.summarize_text('source', as_=EnumValue('CLAU'))
        self.assertEqual(self.events, [])


if __name__ == "__main__":
    unittest.main()
