"""DT4 feed parsing wire tests; all replies are injected native descriptors."""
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


class GetFeedItemsTests(unittest.TestCase):
    def test_exact_event_source_and_base_url_match_dictionary(self):
        source = json.loads((Path(__file__).resolve().parents[1] / 'docs/compatibility/dictionaries.json').read_text())['dt4']['commands']['DTpacdA5']
        self.assertFalse(source['direct']['optional'])
        self.assertEqual(source['direct']['types'], ['text'])
        self.assertEqual(source['parameters']['baseURL']['code'], 'DTbU')
        self.assertEqual(source['result']['types'], ['feed item[]', 'missing value'])
        app, events = client()
        app.get_feed_items('', base_url='')
        event = events[-1]
        self.assertEqual(unpack(event.attribute('evcl')), EnumValue('DTpa'))
        self.assertEqual(unpack(event.attribute('evid')), EnumValue('cdA5'))
        self.assertEqual(event.count, 2)
        self.assertEqual((event.param('----').type, event.param('----').data), (pack('').type, pack('').data))
        self.assertEqual(unpack(event.param('DTbU')), '')
        app.get_feed_items('<rss/>', base_url=None)
        self.assertEqual(events[-1].count, 1)
        self.assertIsNone(events[-1].param('DTbU'))

    def test_typed_item_list_empty_and_missing_results(self):
        expected = {'DNti': 'Title', 'pURL': 'https://example.invalid/item', 'tags': [], 'DNec': [], 'DNlm': '2026-11-01'}
        item = pack(AERecord(expected)).coerce('DNfi')
        self.assertIsNotNone(item)
        app, _ = client(result=[item])
        self.assertEqual(app.get_feed_items('<rss/>'), [expected])
        for result, expected in (([], []), (None, None), (EnumValue('msng'), None)):
            app, _ = client(result=result)
            self.assertEqual(app.get_feed_items(''), expected)

    def test_required_source_and_dt3_refuse_without_sending(self):
        app, events = client()
        with self.assertRaises(TypeError): app.get_feed_items()
        with self.assertRaises(TypeError): app.get_feed_items('', '')
        self.assertEqual(events, [])
        old, events = client('dt3')
        with self.assertRaises(UnsupportedFeatureError): old.get_feed_items('')
        self.assertEqual(events, [])
