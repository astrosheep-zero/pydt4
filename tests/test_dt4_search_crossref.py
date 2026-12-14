"""DT4 CrossRef wire tests; injected native replies, no external requests."""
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


class SearchCrossRefTests(unittest.TestCase):
    def test_public_names_map_to_raw_cocoa_keys_and_zero_is_preserved(self):
        source = json.loads((Path(__file__).resolve().parents[1] / 'docs/compatibility/dictionaries.json').read_text())['dt4']['commands']['DTpacdb6']
        self.assertFalse(source['direct']['optional'])
        self.assertEqual({k: v['code'] for k, v in source['parameters'].items()}, {'maxResults': 'DTmr', 'contactEmail': 'DTem'})
        app, events = client()
        app.search_crossref('', maximum_results=0, contact_email='')
        event = events[-1]
        self.assertEqual(unpack(event.attribute('evcl')), EnumValue('DTpa'))
        self.assertEqual(unpack(event.attribute('evid')), EnumValue('cdb6'))
        self.assertEqual(event.count, 3)
        self.assertEqual(unpack(event.param('----')), '')
        self.assertEqual(event.param('DTmr').type, fourcc('long'))
        self.assertEqual(unpack(event.param('DTmr')), 0)
        self.assertEqual(unpack(event.param('DTem')), '')
        app.search_crossref('example')
        self.assertEqual(events[-1].count, 1)
        self.assertIsNone(events[-1].param('DTmr'))
        self.assertIsNone(events[-1].param('DTem'))

    def test_typed_metadata_list_empty_and_missing_results(self):
        expected = {'Ddoi': '10.0000/example', 'DNti': 'Example', 'CHat': ['Author'], 'DTyr': '2026'}
        item = pack(AERecord(expected)).coerce('DTdo')
        self.assertIsNotNone(item)
        app, _ = client(result=[item])
        self.assertEqual(app.search_crossref('example'), [expected])
        for result, expected in (([], []), (None, None), (EnumValue('msng'), None)):
            app, _ = client(result=result)
            self.assertEqual(app.search_crossref('example'), expected)

    def test_required_query_and_dt3_refuse_without_sending(self):
        app, events = client()
        with self.assertRaises(TypeError): app.search_crossref()
        with self.assertRaises(TypeError): app.search_crossref('query', 1)
        self.assertEqual(events, [])
        old, events = client('dt3')
        with self.assertRaises(UnsupportedFeatureError): old.search_crossref('example')
        self.assertEqual(events, [])
