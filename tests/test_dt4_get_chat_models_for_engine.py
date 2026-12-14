"""Offline native descriptors only: no application or service is contacted."""
import ctypes as C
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
            'docs/compatibility/dictionaries.json').read_text())['dt4']['commands']['DTpacdb0']
        raw = self.app.terminology.commands['getChatModelsForEngineCmd']
        self.assertEqual(raw['AppleEventClassCode'] + raw['AppleEventCode'], source['event'])
        self.assertEqual({k: v['AppleEventCode'] for k, v in raw.get('Arguments', {}).items()},
                         {k: v['code'] for k, v in source['parameters'].items()})
        self.assertEqual(self.app.terminology.required_arguments.get('getChatModelsForEngineCmd', []),
                         [k for k, v in source['parameters'].items() if not v['optional']])


    def test_engine_names_codes_enum_and_model_list(self):
        self.response = ['model-a', 'model-b']
        for engine in ('ChatGPT', 'CGPT', EnumValue('CGPT')):
            with self.subTest(engine=engine):
                self.assertEqual(self.app.get_chat_models_for_engine(engine), self.response)
                event = self.events[-1]
                self.assertEqual(unpack(event.attribute('evcl')), EnumValue('DTpa'))
                self.assertEqual(unpack(event.attribute('evid')), EnumValue('cdb0'))
                self.assertEqual(event.param('----').type, fourcc('enum'))
                self.assertEqual(unpack(event.param('----')), EnumValue('CGPT'))

    def test_empty_reply_invalid_domain_and_client_isolation(self):
        self.response = []
        self.assertEqual(self.app.get_chat_models_for_engine('Ollama'), [])
        with self.assertRaises(ValueError): self.app.get_chat_models_for_engine(EnumValue('mkdn'))
        self.assertEqual(len(self.events), 1)
        from copy import deepcopy
        custom = deepcopy(self.app.terminology)
        custom.enumerations['ChatEngine']['Enumerators']['LocalTest'] = 'tst1'
        local = DEVONthink(terminology=custom, sender=self.sender)
        local.get_chat_models_for_engine('LocalTest')
        self.assertEqual(unpack(self.events[-1].param('----')), EnumValue('tst1'))
        with self.assertRaises(ValueError): self.app.get_chat_models_for_engine('LocalTest')

    def test_dt3_refuses_without_sending(self):
        app = DEVONthink(terminology='dt3', sender=self.sender)
        with self.assertRaises(UnsupportedFeatureError): app.get_chat_models_for_engine('ChatGPT')
        self.assertEqual(self.events, [])
