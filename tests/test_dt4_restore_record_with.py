"""Offline native descriptors only: no application or service is contacted."""
import ctypes as C
import json
from pathlib import Path
import unittest

from pydt4 import DEVONthink, Record, UnsupportedFeatureError
from pydt4.aevent import EnumValue, factory, fourcc, id_spec, pack, unpack


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.response = None
        self.app = DEVONthink(terminology='dt4', sender=self.sender)

    def sender(self, event, timeout):
        self.events.append(event)
        reply = factory('appleEventWithEventClass:eventID:targetDescriptor:returnID:transactionID:',
            fourcc('aevt'), fourcc('ansr'), factory('nullDescriptor').ptr, -1, 0,
            argtypes=(C.c_uint32, C.c_uint32, C.c_void_p, C.c_int16, C.c_int32))
        reply.put_param('----', pack(self.response))
        return reply

    def test_normalized_dictionary_contract(self):
        source = json.loads((Path(__file__).resolve().parents[1] /
            'docs/compatibility/dictionaries.json').read_text())['dt4']['commands']['DTpacda8']
        raw = self.app.terminology.commands['restoreRecordWithCmd']
        self.assertEqual(raw['AppleEventClassCode'] + raw['AppleEventCode'], source['event'])
        self.assertEqual({k: v['AppleEventCode'] for k, v in raw.get('Arguments', {}).items()},
                         {k: v['code'] for k, v in source['parameters'].items()})
        self.assertEqual(self.app.terminology.required_arguments.get('restoreRecordWithCmd', []),
                         [k for k, v in source['parameters'].items() if not v['optional']])


    def test_named_version_without_direct_and_boolean_reply(self):
        version = Record(self.app._bridge, id_spec('DTrc', 12))
        for response in (True, False):
            self.response = response
            self.assertIs(self.app.restore_record_with(version=version), response)
            event = self.events[-1]
            self.assertEqual(unpack(event.attribute('evcl')), EnumValue('DTpa'))
            self.assertEqual(unpack(event.attribute('evid')), EnumValue('cda8'))
            self.assertIsNone(event.param('----'))
            self.assertEqual(event.param('vers').type, fourcc('obj '))
            self.assertEqual(event.param('vers').data, version._spec.data)

    def test_version_is_required_and_keyword_only(self):
        version = Record(self.app._bridge, id_spec('DTrc', 12))
        with self.assertRaises(TypeError): self.app.restore_record_with()
        with self.assertRaises(TypeError): self.app.restore_record_with(version)
        with self.assertRaises(TypeError): self.app.restore_record_with(version=None)
        self.assertEqual(self.events, [])

    def test_dt3_refuses_without_sending(self):
        app = DEVONthink(terminology='dt3', sender=self.sender)
        with self.assertRaises(UnsupportedFeatureError):
            app.restore_record_with(version=Record(app._bridge, id_spec('DTrc', 12)))
        self.assertEqual(self.events, [])
