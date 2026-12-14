"""DT4 model capability wire tests; no provider or application calls."""
import ctypes as C
import json
from pathlib import Path
import unittest

from pydt4 import DEVONthink, UnsupportedFeatureError
from pydt4.aevent import AERecord, EnumValue, factory, fourcc, pack, unpack


def client(version='dt4', result=None):
    events = []
    def sender(event, timeout):
        events.append(event)
        reply = factory('appleEventWithEventClass:eventID:targetDescriptor:returnID:transactionID:',
            fourcc('aevt'), fourcc('ansr'), factory('nullDescriptor').ptr, -1, 0,
            argtypes=(C.c_uint32, C.c_uint32, C.c_void_p, C.c_int16, C.c_int32))
        if result is not None: reply.put_param('----', pack(result))
        return reply
    return DEVONthink(terminology=version, sender=sender), events


class GetChatCapabilitiesTests(unittest.TestCase):
    def test_engine_direct_and_model_named_match_dictionary(self):
        source = json.loads((Path(__file__).resolve().parents[1] / 'docs/compatibility/dictionaries.json').read_text())['dt4']['commands']['DTpacdb1']
        self.assertEqual(source['direct']['types'], ['chat engine'])
        self.assertEqual(source['parameters']['model']['code'], 'DTmd')
        self.assertFalse(source['parameters']['model']['optional'])
        app, events = client()
        for engine in ('ChatGPT', 'CGPT', EnumValue('CGPT')):
            app.get_chat_capabilities_for_engine(engine, model='')
            event = events[-1]
            self.assertEqual(unpack(event.attribute('evcl')), EnumValue('DTpa'))
            self.assertEqual(unpack(event.attribute('evid')), EnumValue('cdb1'))
            self.assertEqual(event.count, 2)
            self.assertEqual(event.param('----').type, fourcc('enum'))
            self.assertEqual(unpack(event.param('----')), EnumValue('CGPT'))
            self.assertEqual(unpack(event.param('DTmd')), '')

    def test_typed_record_and_missing_results(self):
        expected = {'CHcw': 32768, 'CHds': False, 'DTtn': True, 'DTtl': False, 'CHvi': True}
        result = pack(AERecord(expected)).coerce('CHmc')
        self.assertIsNotNone(result)
        app, _ = client(result=result)
        self.assertEqual(app.get_chat_capabilities_for_engine('Ollama', model='local-model'), expected)
        for result in (None, EnumValue('msng')):
            app, _ = client(result=result)
            self.assertIsNone(app.get_chat_capabilities_for_engine('Ollama', model='local-model'))

    def test_missing_model_wrong_domain_and_dt3_send_nothing(self):
        app, events = client()
        with self.assertRaises(TypeError): app.get_chat_capabilities_for_engine('ChatGPT')
        with self.assertRaises(TypeError): app.get_chat_capabilities_for_engine('ChatGPT', 'model')
        with self.assertRaises(ValueError): app.get_chat_capabilities_for_engine(EnumValue('noca'), model='model')
        self.assertEqual(events, [])
        old, events = client('dt3')
        with self.assertRaises(UnsupportedFeatureError): old.get_chat_capabilities_for_engine('ChatGPT', model='model')
        self.assertEqual(events, [])
