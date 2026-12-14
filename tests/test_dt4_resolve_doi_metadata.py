"""DT4 DOI metadata wire tests; no network requests or database writes."""
import ctypes as C
import json
from pathlib import Path
import unittest

from pydt4 import DEVONthink, Record, UnsupportedFeatureError
from pydt4.aevent import AERecord, EnumValue, factory, fourcc, id_spec, pack, unpack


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


class ResolveDOIMetadataTests(unittest.TestCase):
    def test_explicit_false_empty_strings_and_record_match_dictionary(self):
        source = json.loads((Path(__file__).resolve().parents[1] / 'docs/compatibility/dictionaries.json').read_text())['dt4']['commands']['DTpacdb3']
        self.assertTrue(source['direct']['optional'])
        self.assertEqual({k: v['code'] for k, v in source['parameters'].items()},
            {'record': 'DTrc', 'apply': 'DTap', 'rename': 'DTrn', 'contactEmail': 'DTem'})
        app, events = client()
        record = Record(app._bridge, id_spec('DTrc', 7))
        app.resolve_doi_metadata('', record=record, apply=False, rename=False, contact_email='')
        event = events[-1]
        self.assertEqual(unpack(event.attribute('evcl')), EnumValue('DTpa'))
        self.assertEqual(unpack(event.attribute('evid')), EnumValue('cdb3'))
        self.assertEqual(event.count, 5)
        self.assertEqual(unpack(event.param('----')), '')
        self.assertEqual((event.param('DTrc').type, event.param('DTrc').data), (fourcc('obj '), record._spec.data))
        for code, value in [('DTap', False), ('DTrn', False), ('DTem', '')]:
            self.assertEqual(unpack(event.param(code)), value)

    def test_omission_preserves_application_defaults(self):
        app, events = client()
        app.resolve_doi_metadata()
        self.assertEqual(events[-1].count, 0)
        record = Record(app._bridge, id_spec('DTrc', 7))
        app.resolve_doi_metadata(record=record)
        self.assertEqual(events[-1].count, 1)
        for code in ('----', 'DTap', 'DTrn', 'DTem'):
            self.assertIsNone(events[-1].param(code))

    def test_typed_metadata_and_missing_results(self):
        expected = {'Ddoi': '10.0000/example', 'DNti': 'Example', 'CHat': ['Author'], 'DTyr': '2026', 'DTpu': ''}
        result = pack(AERecord(expected)).coerce('DTdo')
        self.assertIsNotNone(result)
        app, _ = client(result=result)
        self.assertEqual(app.resolve_doi_metadata('10.0000/example', apply=False, rename=False), expected)
        for result in (None, EnumValue('msng')):
            app, _ = client(result=result)
            self.assertIsNone(app.resolve_doi_metadata())

    def test_named_arguments_and_dt3_refuse_without_sending(self):
        app, events = client()
        with self.assertRaises(TypeError): app.resolve_doi_metadata('doi', None)
        self.assertEqual(events, [])
        old, events = client('dt3')
        with self.assertRaises(UnsupportedFeatureError): old.resolve_doi_metadata()
        self.assertEqual(events, [])
