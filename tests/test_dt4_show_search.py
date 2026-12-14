"""DT4 show-search wire tests; never open or modify a real window."""
import ctypes as C
import json
from pathlib import Path
import unittest

from pydt4 import DEVONthink, UnsupportedFeatureError
from pydt4.aevent import EnumValue, factory, fourcc, pack, unpack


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


class ShowSearchTests(unittest.TestCase):
    def test_dictionary_event_and_explicit_false_empty_query(self):
        source = json.loads((Path(__file__).resolve().parents[1] / 'docs/compatibility/dictionaries.json').read_text())['dt4']['commands']['DTpacdaa']
        self.assertTrue(source['direct']['optional'])
        self.assertEqual({k: v['code'] for k, v in source['parameters'].items()}, {'comparison': 'DTcp', 'excludeSubgroups': 'DTqx'})
        app, events = client(result=False)
        self.assertFalse(app.show_search('', comparison='related', exclude_subgroups=False))
        event = events[-1]
        self.assertEqual(unpack(event.attribute('evcl')), EnumValue('DTpa'))
        self.assertEqual(unpack(event.attribute('evid')), EnumValue('cdaa'))
        self.assertEqual(event.count, 3)
        self.assertEqual(unpack(event.param('----')), '')
        self.assertEqual(event.param('DTcp').type, fourcc('enum'))
        self.assertEqual(unpack(event.param('DTcp')), EnumValue('simi'))
        self.assertEqual(unpack(event.param('DTqx')), False)

    def test_omission_and_enum_forms(self):
        app, events = client(result=True)
        self.assertTrue(app.show_search())
        self.assertEqual(events[-1].count, 0)
        for value in ('no case', 'noca', EnumValue('noca')):
            self.assertTrue(app.show_search('needle', comparison=value))
            self.assertEqual(unpack(events[-1].param('DTcp')), EnumValue('noca'))
            self.assertIsNone(events[-1].param('DTqx'))
        with self.assertRaises(ValueError): app.show_search('', comparison=EnumValue('CGPT'))
        with self.assertRaises(TypeError): app.show_search('', in_=None)
        self.assertEqual(len(events), 4)

    def test_dt3_refuses_without_sending_even_with_shared_comparison(self):
        app, events = client('dt3')
        for kwargs in ({}, {'comparison': 'no case', 'exclude_subgroups': False}):
            with self.assertRaises(UnsupportedFeatureError): app.show_search(**kwargs)
        self.assertEqual(events, [])
