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

    def test_database_scope_is_not_converted_to_root_and_false_is_retained(self):
        database = self.app.databases[0]
        self.result = pack(False)
        self.assertIs(self.app.exists_record_with_content_hash('', in_=database), False)
        event = self.assert_wire('cd9d', {'in': 'DTin'}, direct=True)
        self.assertEqual(unpack(event.param('----')), '')
        self.assertEqual(event.param('DTin').type, fourcc('obj '))
        self.assertEqual(event.param('DTin').data, database._spec.data)
        self.assertEqual(len(self.events), 1)  # No database.root property fetch.

    def test_default_scope_and_true_reply(self):
        self.result = pack(True)
        self.assertIs(self.app.exists_record_with_content_hash('content-hash', in_=None), True)
        event = self.assert_wire('cd9d', {}, direct=True)
        self.assertEqual(unpack(event.param('----')), 'content-hash')

    def test_dt3_refuses_before_sender(self):
        with self.assertRaises(UnsupportedFeatureError):
            self.old.exists_record_with_content_hash('content-hash')
        self.assertEqual(self.events, [])


if __name__ == "__main__":
    unittest.main()
