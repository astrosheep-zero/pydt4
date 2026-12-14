"""DT4 attachment import wire tests; no documents are read or mutated."""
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


class ImportAttachmentsTests(unittest.TestCase):
    def test_named_record_and_destination_match_dictionary(self):
        source = json.loads((Path(__file__).resolve().parents[1] / 'docs/compatibility/dictionaries.json').read_text())['dt4']['commands']['DTpacdA6']
        self.assertIsNone(source['direct'])
        self.assertFalse(source['parameters']['record']['optional'])
        self.assertEqual({k: v['code'] for k, v in source['parameters'].items()}, {'record': 'DTrc', 'to': 'DTto'})
        app, events = client()
        record = Record(app._bridge, id_spec('DTrc', 1))
        destination = Record(app._bridge, id_spec('DTpr', 2))
        app.import_attachments(record=record, to=destination)
        event = events[-1]
        self.assertEqual(unpack(event.attribute('evcl')), EnumValue('DTpa'))
        self.assertEqual(unpack(event.attribute('evid')), EnumValue('cdA6'))
        self.assertIsNone(event.param('----'))
        self.assertEqual(event.count, 2)
        for code, obj in [('DTrc', record), ('DTto', destination)]:
            self.assertEqual((event.param(code).type, event.param(code).data), (fourcc('obj '), obj._spec.data))
        app.import_attachments(record=record)
        self.assertEqual(events[-1].count, 1)
        self.assertIsNone(events[-1].param('DTto'))

    def test_returned_records_keep_client_and_empty_missing_results(self):
        spec = id_spec('DTrc', 8)
        app, _ = client(result=[spec])
        records = app.import_attachments(record=Record(app._bridge, id_spec('DTrc', 1)))
        self.assertEqual(len(records), 1)
        self.assertIsInstance(records[0], Record)
        self.assertIs(records[0]._bridge, app._bridge)
        self.assertEqual(records[0]._spec.data, spec.data)
        for result, expected in (([], []), (None, []), (EnumValue('msng'), [])):
            app, _ = client(result=result)
            self.assertEqual(app.import_attachments(record=Record(app._bridge, id_spec('DTrc', 1))), expected)

    def test_required_keyword_and_dt3_refuse_without_sending(self):
        app, events = client()
        record = Record(app._bridge, id_spec('DTrc', 1))
        with self.assertRaises(TypeError): app.import_attachments()
        with self.assertRaises(TypeError): app.import_attachments(record)
        self.assertEqual(events, [])
        old, events = client('dt3')
        with self.assertRaises(UnsupportedFeatureError): old.import_attachments(record=Record(old._bridge, record._spec))
        self.assertEqual(events, [])
