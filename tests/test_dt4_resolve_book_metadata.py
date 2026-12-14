"""Offline native descriptors only: no application or service is contacted."""
import ctypes as C
import json
from pathlib import Path
import unittest

from pydt4 import DEVONthink, Record, UnsupportedFeatureError
from pydt4.aevent import AERecord, EnumValue, factory, fourcc, id_spec, pack, unpack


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
            'docs/compatibility/dictionaries.json').read_text())['dt4']['commands']['DTpacdb4']
        raw = self.app.terminology.commands['resolveBookMetadataCmd']
        self.assertEqual(raw['AppleEventClassCode'] + raw['AppleEventCode'], source['event'])
        self.assertEqual({k: v['AppleEventCode'] for k, v in raw.get('Arguments', {}).items()},
                         {k: v['code'] for k, v in source['parameters'].items()})
        self.assertEqual(self.app.terminology.required_arguments.get('resolveBookMetadataCmd', []),
                         [k for k, v in source['parameters'].items() if not v['optional']])


    def test_query_record_false_flags_api_key_and_record_result(self):
        record = Record(self.app._bridge, id_spec('DTrc', 7))
        self.response = AERecord({'DNti': 'Title', 'CHat': ['Author'], 'DTpc': 0, 'conT': 'open_library'})
        result = self.app.resolve_book_metadata('', record=record, apply=False, rename=False, api_key='')
        event = self.events[-1]
        self.assertEqual(unpack(event.attribute('evcl')), EnumValue('DTpa'))
        self.assertEqual(unpack(event.attribute('evid')), EnumValue('cdb4'))
        self.assertEqual(unpack(event.param('----')), '')
        self.assertEqual(event.param('DTrc').data, record._spec.data)
        for code in ('DTap', 'DTrn'):
            self.assertFalse(unpack(event.param(code)))
            self.assertIn(event.param(code).type, (fourcc('bool'), fourcc('fals')))
        self.assertEqual(unpack(event.param('DTky')), '')
        self.assertEqual(result, dict(self.response))
        self.app.resolve_book_metadata('isbn', api_key='offline-test-placeholder')
        self.assertEqual(unpack(self.events[-1].param('DTky')), 'offline-test-placeholder')

    def test_default_omission_missing_and_empty_result(self):
        self.response = EnumValue('msng')
        self.assertIsNone(self.app.resolve_book_metadata())
        for code in ('----', 'DTrc', 'DTap', 'DTrn', 'DTky'):
            self.assertIsNone(self.events[-1].param(code))
        self.response = {}
        self.assertEqual(self.app.resolve_book_metadata('query', apply=True, rename=True), {})
        self.assertTrue(unpack(self.events[-1].param('DTap')))
        self.assertTrue(unpack(self.events[-1].param('DTrn')))

    def test_dt3_refuses_without_sending(self):
        app = DEVONthink(terminology='dt3', sender=self.sender)
        with self.assertRaises(UnsupportedFeatureError): app.resolve_book_metadata('query', api_key='')
        self.assertEqual(self.events, [])
