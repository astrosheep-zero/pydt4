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

    def test_named_record_and_client_bound_version(self):
        self.result = id_spec('DTrc', 42)
        version = self.app.save_version(record=self.record)
        event = self.assert_wire('cda6', {'record': 'DTrc'})
        self.assertEqual(event.param('DTrc').type, fourcc('obj '))
        self.assertEqual(event.param('DTrc').data, self.record._spec.data)
        self.assertIsInstance(version, Record)
        self.assertIs(version._bridge, self.app._bridge)
        self.assertEqual(version._spec.data, self.result.data)

    def test_missing_results(self):
        for value in (EnumValue('msng'), None):
            self.result = pack(value)
            self.assertIsNone(self.app.save_version(record=self.record))

    def test_required_keyword_and_dt3_refusal_send_nothing(self):
        with self.assertRaises(TypeError):
            self.app.save_version()
        with self.assertRaises(TypeError):
            self.app.save_version(self.record)
        with self.assertRaises(TypeError):
            self.app.save_version(record=None)
        with self.assertRaises(UnsupportedFeatureError):
            self.old.save_version(record=self.record)
        self.assertEqual(self.events, [])


if __name__ == "__main__":
    unittest.main()
