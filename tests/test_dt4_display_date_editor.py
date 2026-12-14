"""Offline native descriptors only: no application or service is contacted."""
import ctypes as C
from datetime import datetime, timezone
import json
from pathlib import Path
import unittest

from pydt4 import DEVONthink, UnsupportedFeatureError
from pydt4.aevent import EnumValue, factory, fourcc, pack, unpack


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
            'docs/compatibility/dictionaries.json').read_text())['dt4']['commands']['DTpacd9f']
        raw = self.app.terminology.commands['displayDateEditorCmd']
        self.assertEqual(raw['AppleEventClassCode'] + raw['AppleEventCode'], source['event'])
        self.assertEqual({k: v['AppleEventCode'] for k, v in raw.get('Arguments', {}).items()},
                         {k: v['code'] for k, v in source['parameters'].items()})
        self.assertEqual(self.app.terminology.required_arguments.get('displayDateEditorCmd', []),
                         [k for k, v in source['parameters'].items() if not v['optional']])


    def test_title_date_and_info_descriptors(self):
        date = datetime(2030, 2, 3, 14, 5, tzinfo=timezone.utc)
        self.response = date
        self.assertEqual(self.app.display_date_editor('', default_date=date, info=''), date)
        event = self.events[-1]
        self.assertEqual(unpack(event.attribute('evcl')), EnumValue('DTpa'))
        self.assertEqual(unpack(event.attribute('evid')), EnumValue('cd9f'))
        self.assertEqual(unpack(event.param('----')), '')
        self.assertEqual(event.param('dfdt').type, fourcc('ldt '))
        self.assertEqual(unpack(event.param('dfdt')), date)
        self.assertEqual(unpack(event.param('info')), '')

    def test_none_omits_all_optional_values_and_missing_reply(self):
        self.response = EnumValue('msng')
        self.assertIsNone(self.app.display_date_editor(None, default_date=None, info=None))
        for code in ('----', 'dfdt', 'info'): self.assertIsNone(self.events[-1].param(code))
        self.response = None
        self.assertIsNone(self.app.display_date_editor())

    def test_dt3_refuses_without_sending(self):
        app = DEVONthink(terminology='dt3', sender=self.sender)
        with self.assertRaises(UnsupportedFeatureError): app.display_date_editor()
        self.assertEqual(self.events, [])
