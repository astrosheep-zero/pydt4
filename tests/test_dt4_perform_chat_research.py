"""Offline native descriptors only: no application or service is contacted."""
import ctypes as C
import json
from pathlib import Path
import unittest

from pydt4 import DEVONthink, UnsupportedFeatureError
from pydt4.aevent import AERecord, EnumValue, factory, fourcc, pack, unpack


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
            'docs/compatibility/dictionaries.json').read_text())['dt4']['commands']['DTpacdaf']
        raw = self.app.terminology.commands['performChatResearchCmd']
        self.assertEqual(raw['AppleEventClassCode'] + raw['AppleEventCode'], source['event'])
        self.assertEqual({k: v['AppleEventCode'] for k, v in raw.get('Arguments', {}).items()},
                         {k: v['code'] for k, v in source['parameters'].items()})
        self.assertEqual(self.app.terminology.required_arguments.get('performChatResearchCmd', []),
                         [k for k, v in source['parameters'].items() if not v['optional']])


    def test_query_sources_limit_and_structured_result(self):
        self.response = [AERecord({'DNti': 'Title', 'DNtc': 'Text', 'CHas': 'Abstract',
                                   'CHat': 'Author', 'pURL': 'https://example.invalid/'})]
        result = self.app.perform_chat_research('', sources=[], maximum_results=0)
        event = self.events[-1]
        self.assertEqual(unpack(event.attribute('evcl')), EnumValue('DTpa'))
        self.assertEqual(unpack(event.attribute('evid')), EnumValue('cdaf'))
        self.assertEqual(unpack(event.param('----')), '')
        self.assertEqual(event.param('DTrs').type, fourcc('list'))
        self.assertEqual(unpack(event.param('DTrs')), [])
        self.assertEqual(event.param('DTmr').type, fourcc('long'))
        self.assertEqual(unpack(event.param('DTmr')), 0)
        self.assertEqual(result, [dict(self.response[0])])
        self.app.perform_chat_research('query', sources=['databases', 'arXiv'], maximum_results=5)
        self.assertEqual(unpack(self.events[-1].param('DTrs')), ['databases', 'arXiv'])
        self.assertEqual(unpack(self.events[-1].param('DTmr')), 5)

    def test_empty_missing_and_required_arguments(self):
        for response, expected in (([], []), (EnumValue('msng'), None), (None, None)):
            self.response = response
            self.assertEqual(self.app.perform_chat_research('q', sources=['web'], maximum_results=1), expected)
        count = len(self.events)
        with self.assertRaises(TypeError): self.app.perform_chat_research('q', sources=[])
        with self.assertRaises(TypeError): self.app.perform_chat_research('q', maximum_results=1)
        self.assertEqual(len(self.events), count)

    def test_dt3_refuses_without_sending(self):
        app = DEVONthink(terminology='dt3', sender=self.sender)
        with self.assertRaises(UnsupportedFeatureError):
            app.perform_chat_research('q', sources=['databases'], maximum_results=1)
        self.assertEqual(self.events, [])
