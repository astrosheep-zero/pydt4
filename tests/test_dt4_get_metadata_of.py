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
            'docs/compatibility/dictionaries.json').read_text())['dt4']['commands']['DTpacda4']
        raw = self.app.terminology.commands['getMetadataOfCmd']
        self.assertEqual(raw['AppleEventClassCode'] + raw['AppleEventCode'], source['event'])
        self.assertEqual({k: v['AppleEventCode'] for k, v in raw.get('Arguments', {}).items()},
                         {k: v['code'] for k, v in source['parameters'].items()})
        self.assertEqual(self.app.terminology.required_arguments.get('getMetadataOfCmd', []),
                         [k for k, v in source['parameters'].items() if not v['optional']])


    def test_html_and_markdown_independent_and_dictionary_reply(self):
        self.response = {'title': 'Example', 'nested': {'empty': []}}
        self.assertEqual(self.app.get_metadata_of('<title>Example</title>',
            base_url='https://example.invalid/', markdown=''), self.response)
        event = self.events[-1]
        self.assertEqual(unpack(event.attribute('evcl')), EnumValue('DTpa'))
        self.assertEqual(unpack(event.attribute('evid')), EnumValue('cda4'))
        self.assertEqual(unpack(event.param('----')), '<title>Example</title>')
        self.assertEqual(unpack(event.param('DTbU')), 'https://example.invalid/')
        self.assertEqual(unpack(event.param('mkdn')), '')
        self.app.get_metadata_of(markdown='# Example')
        self.assertIsNone(self.events[-1].param('----'))
        self.assertIsNone(self.events[-1].param('DTbU'))
        self.assertEqual(unpack(self.events[-1].param('mkdn')), '# Example')

    def test_omission_empty_source_and_custom_metadata_api_preserved(self):
        self.response = EnumValue('msng')
        self.assertIsNone(self.app.get_metadata_of())
        for code in ('----', 'DTbU', 'mkdn'): self.assertIsNone(self.events[-1].param(code))
        self.response = {}
        self.assertEqual(self.app.get_metadata_of(''), {})
        self.assertEqual(unpack(self.events[-1].param('----')), '')
        record = Record(self.app._bridge, id_spec('DTrc', 7))
        self.app.get_metadata(for_='custom', from_=record, default_value='fallback')
        self.assertEqual(unpack(self.events[-1].attribute('evid')), EnumValue('cd9c'))
        self.assertEqual(unpack(self.events[-1].param('DTfo')), 'custom')

    def test_dt3_refuses_without_sending(self):
        app = DEVONthink(terminology='dt3', sender=self.sender)
        with self.assertRaises(UnsupportedFeatureError): app.get_metadata_of(markdown='')
        self.assertEqual(self.events, [])
