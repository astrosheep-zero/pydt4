"""DT4 batch configuration wire tests; never execute a real configuration."""
import ctypes as C
import json
from pathlib import Path
import unittest

from pydt4 import DEVONthink, Record, UnsupportedFeatureError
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


class PerformBatchConfigurationTests(unittest.TestCase):
    def test_name_direct_record_named_and_boolean_reply_match_dictionary(self):
        source = json.loads((Path(__file__).resolve().parents[1] / 'docs/compatibility/dictionaries.json').read_text())['dt4']['commands']['DTpacdb2']
        self.assertFalse(source['direct']['optional'])
        self.assertEqual(source['parameters']['record']['types'], ['record', 'record[]'])
        self.assertEqual(source['parameters']['record']['code'], 'DTrc')
        for result in (False, True):
            app, events = client(result=result)
            record = Record(app._bridge, id_spec('DTrc', 7))
            self.assertIs(app.perform_batch_configuration('', record=record), result)
            event = events[-1]
            self.assertEqual(unpack(event.attribute('evcl')), EnumValue('DTpa'))
            self.assertEqual(unpack(event.attribute('evid')), EnumValue('cdb2'))
            self.assertEqual(event.count, 2)
            self.assertEqual(unpack(event.param('----')), '')
            self.assertEqual((event.param('DTrc').type, event.param('DTrc').data), (fourcc('obj '), record._spec.data))

    def test_record_list_and_empty_list_are_preserved(self):
        app, events = client(result=False)
        records = [Record(app._bridge, id_spec('DTrc', i)) for i in (3, 5)]
        self.assertFalse(app.perform_batch_configuration('Example', record=records))
        desc = events[-1].param('DTrc')
        self.assertEqual(desc.type, fourcc('list'))
        self.assertEqual(desc.count, 2)
        self.assertEqual([desc.item(i).data for i in (1, 2)], [r._spec.data for r in records])
        app.perform_batch_configuration('Example', record=[])
        self.assertEqual(events[-1].param('DTrc').type, fourcc('list'))
        self.assertEqual(unpack(events[-1].param('DTrc')), [])

    def test_required_arguments_and_dt3_refuse_without_sending(self):
        app, events = client()
        with self.assertRaises(TypeError): app.perform_batch_configuration('Example')
        with self.assertRaises(TypeError): app.perform_batch_configuration(record=[])
        with self.assertRaises(TypeError): app.perform_batch_configuration('Example', [])
        self.assertEqual(events, [])
        old, events = client('dt3')
        with self.assertRaises(UnsupportedFeatureError): old.perform_batch_configuration('Example', record=[])
        self.assertEqual(events, [])
