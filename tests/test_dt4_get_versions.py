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

    def test_named_record_and_client_bound_version_list(self):
        self.result = pack([id_spec('DTrc', 10), id_spec('DTrc', 11)])
        versions = self.app.get_versions(record=self.record)
        event = self.assert_wire('cda7', {'record': 'DTrc'})
        self.assertEqual(event.param('DTrc').type, fourcc('obj '))
        self.assertEqual(event.param('DTrc').data, self.record._spec.data)
        self.assertEqual(len(versions), 2)
        for version, identity in zip(versions, (10, 11)):
            self.assertIsInstance(version, Record)
            self.assertIs(version._bridge, self.app._bridge)
            self.assertEqual(version._spec.data, id_spec('DTrc', identity).data)

    def test_empty_and_missing_results(self):
        for value, expected in [([], []), (EnumValue('msng'), []), (None, [])]:
            self.result = pack(value)
            self.assertEqual(self.app.get_versions(record=self.record), expected)

    def test_required_keyword_and_dt3_refusal_send_nothing(self):
        with self.assertRaises(TypeError):
            self.app.get_versions()
        with self.assertRaises(TypeError):
            self.app.get_versions(self.record)
        with self.assertRaises(TypeError):
            self.app.get_versions(record=None)
        with self.assertRaises(UnsupportedFeatureError):
            self.old.get_versions(record=self.record)
        self.assertEqual(self.events, [])


if __name__ == "__main__":
    unittest.main()
