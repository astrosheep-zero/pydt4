"""DT4 chat dialog wire tests; native descriptors, no application/UI calls."""
import ctypes as C
import json
from pathlib import Path
import unittest

from pydt4 import DEVONthink, ThinkTab, ThinkWindow, UnsupportedFeatureError
from pydt4.aevent import EnumValue, factory, fourcc, id_spec, pack, unpack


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


class DisplayChatDialogTests(unittest.TestCase):
    def test_wire_matches_normalized_dictionary_and_maps_name_to_title(self):
        source = json.loads((Path(__file__).resolve().parents[1] / 'docs/compatibility/dictionaries.json').read_text())['dt4']['commands']['DTpacdf0']
        self.assertEqual(source['direct']['types'], ['specifier'])
        self.assertFalse(source['parameters']['prompt']['optional'])
        self.assertEqual({k: v['code'] for k, v in source['parameters'].items()},
            {'title': 'pnam', 'role': 'Drol', 'prompt': 'Dpro', 'model': 'DTmd', 'engine': 'DTeg', 'temperature': 'DTtm'})
        app, events = client(result='answer')
        target = ThinkWindow(app._bridge, id_spec('thwi', 7))
        self.assertEqual(app.display_chat_dialog(target, prompt='', name='', role='', model='', engine='ChatGPT', temperature=0.0), 'answer')
        event = events[-1]
        self.assertEqual(unpack(event.attribute('evcl')), EnumValue('DTpa'))
        self.assertEqual(unpack(event.attribute('evid')), EnumValue('cdf0'))
        self.assertEqual((event.param('----').type, event.param('----').data), (fourcc('obj '), target._spec.data))
        self.assertEqual(event.count, 7)
        for code, value in [('pnam', ''), ('Drol', ''), ('Dpro', ''), ('DTmd', ''), ('DTeg', EnumValue('CGPT')), ('DTtm', 0.0)]:
            self.assertEqual(unpack(event.param(code)), value)
        self.assertEqual(event.param('DTeg').type, fourcc('enum'))
        self.assertEqual(event.param('DTtm').type, fourcc('doub'))

    def test_required_nullable_prompt_is_present_and_optional_none_is_omitted(self):
        app, events = client(result=EnumValue('msng'))
        target = ThinkTab(app._bridge, id_spec('thtb', 3))
        self.assertIsNone(app.display_chat_dialog(target, prompt=None))
        event = events[-1]
        self.assertEqual(event.count, 2)
        self.assertEqual(event.param('----').data, target._spec.data)
        self.assertEqual(event.param('Dpro').type, fourcc('enum'))
        self.assertEqual(unpack(event.param('Dpro')), EnumValue('msng'))
        for code in ('pnam', 'Drol', 'DTmd', 'DTeg', 'DTtm'):
            self.assertIsNone(event.param(code))
        with self.assertRaises(TypeError): app.display_chat_dialog(target)
        self.assertEqual(len(events), 1)

    def test_engine_names_codes_and_values_are_client_local(self):
        app, events = client()
        target = ThinkTab(app._bridge, id_spec('thtb', 1))
        for engine in ('Ollama', 'OLMA', EnumValue('OLMA')):
            app.display_chat_dialog(target, prompt='hello', engine=engine)
            self.assertEqual(unpack(events[-1].param('DTeg')), EnumValue('OLMA'))
        with self.assertRaises(ValueError): app.display_chat_dialog(target, prompt='', engine=EnumValue('noca'))
        self.assertEqual(len(events), 3)

    def test_dt3_and_invalid_targets_refuse_without_sending(self):
        app, events = client('dt3')
        target = ThinkWindow(app._bridge, id_spec('thwi', 1))
        for kwargs in ({'prompt': None}, {'prompt': '', 'engine': 'ChatGPT'}):
            with self.assertRaises(UnsupportedFeatureError): app.display_chat_dialog(target, **kwargs)
        self.assertEqual(events, [])
        app, events = client()
        for target in (None, 'window'):
            with self.assertRaises(TypeError): app.display_chat_dialog(target, prompt='')
        self.assertEqual(events, [])
