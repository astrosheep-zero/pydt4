"""Offline native descriptors only: no application or service is contacted."""
import ctypes as C
import json
from pathlib import Path
import unittest

from pydt4 import DEVONthink, Record, Database, UnsupportedFeatureError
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
            'docs/compatibility/dictionaries.json').read_text())['dt4']['commands']['DTpacd9e']
        raw = self.app.terminology.commands['lookupRecordsWithContentHashCmd']
        self.assertEqual(raw['AppleEventClassCode'] + raw['AppleEventCode'], source['event'])
        self.assertEqual({k: v['AppleEventCode'] for k, v in raw.get('Arguments', {}).items()},
                         {k: v['code'] for k, v in source['parameters'].items()})
        self.assertEqual(self.app.terminology.required_arguments.get('lookupRecordsWithContentHashCmd', []),
                         [k for k, v in source['parameters'].items() if not v['optional']])


    def test_hash_database_specifier_and_typed_list(self):
        database = Database(self.app._bridge, id_spec('DTkb', 4))
        self.response = [id_spec('DTrc', 7, database._spec)]
        result = self.app.lookup_records_with_content_hash('', in_=database)
        event = self.events[-1]
        self.assertEqual(unpack(event.attribute('evcl')), EnumValue('DTpa'))
        self.assertEqual(unpack(event.attribute('evid')), EnumValue('cd9e'))
        self.assertEqual(unpack(event.param('----')), '')
        self.assertEqual(event.param('DTin').type, fourcc('obj '))
        self.assertEqual(event.param('DTin').data, database._spec.data)
        self.assertEqual(unpack(event.param('DTin').coerce('reco').keyword('want')), EnumValue('DTkb'))
        self.assertEqual(len(self.events), 1)
        self.assertIsInstance(result[0], Record)
        self.assertIs(result[0]._bridge, self.app._bridge)

    def test_default_scope_empty_and_missing_results(self):
        for response, expected in (([], []), (EnumValue('msng'), []), (None, [])):
            with self.subTest(response=response):
                self.response = response
                self.assertEqual(self.app.lookup_records_with_content_hash('abc'), expected)
                self.assertIsNone(self.events[-1].param('DTin'))

    def test_dt3_refuses_without_sending(self):
        app = DEVONthink(terminology='dt3', sender=self.sender)
        with self.assertRaises(UnsupportedFeatureError): app.lookup_records_with_content_hash('abc')
        self.assertEqual(self.events, [])
