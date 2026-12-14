"""DT4 transcription wire tests; no speech/model services are invoked."""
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


class TranscribeTests(unittest.TestCase):
    def test_named_record_language_and_false_timestamps_match_dictionary(self):
        source = json.loads((Path(__file__).resolve().parents[1] / 'docs/compatibility/dictionaries.json').read_text())['dt4']['commands']['DTpacda5']
        self.assertIsNone(source['direct'])
        self.assertEqual(source['parameters']['record']['types'], ['content'])
        self.assertEqual({k: v['code'] for k, v in source['parameters'].items()}, {'record': 'DTrc', 'language': 'lang', 'timestamps': 'tist'})
        app, events = client(result='transcript')
        record = Record(app._bridge, id_spec('DTrc', 7))
        self.assertEqual(app.transcribe(record=record, language='', timestamps=False), 'transcript')
        event = events[-1]
        self.assertEqual(unpack(event.attribute('evcl')), EnumValue('DTpa'))
        self.assertEqual(unpack(event.attribute('evid')), EnumValue('cda5'))
        self.assertIsNone(event.param('----'))
        self.assertEqual(event.count, 3)
        self.assertEqual((event.param('DTrc').type, event.param('DTrc').data), (fourcc('obj '), record._spec.data))
        self.assertEqual(unpack(event.param('lang')), '')
        self.assertEqual(unpack(event.param('tist')), False)

    def test_omission_empty_text_and_missing_results(self):
        for result, expected in (('', ''), (None, None), (EnumValue('msng'), None)):
            app, events = client(result=result)
            self.assertEqual(app.transcribe(record=Record(app._bridge, id_spec('DTrc', 1))), expected)
            self.assertEqual(events[-1].count, 1)
            self.assertIsNone(events[-1].param('lang'))
            self.assertIsNone(events[-1].param('tist'))

    def test_required_keyword_and_dt3_refuse_without_sending(self):
        app, events = client()
        record = Record(app._bridge, id_spec('DTrc', 1))
        with self.assertRaises(TypeError): app.transcribe()
        with self.assertRaises(TypeError): app.transcribe(record)
        self.assertEqual(events, [])
        old, events = client('dt3')
        with self.assertRaises(UnsupportedFeatureError): old.transcribe(record=Record(old._bridge, record._spec))
        self.assertEqual(events, [])
