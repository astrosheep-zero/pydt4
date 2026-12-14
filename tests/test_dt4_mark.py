"""Offline native-descriptor contract; never sends Apple Events to an app."""
import ctypes as C
import json
from pathlib import Path
import unittest

from pydt4 import DEVONthink, Record, UnsupportedFeatureError
from pydt4.aevent import AEDescriptor, EnumValue, factory, fourcc, id_spec, pack, unpack


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.result = pack(None)
        def sender(event, timeout):
            self.events.append(event)
            reply = factory('appleEventWithEventClass:eventID:targetDescriptor:returnID:transactionID:',
                fourcc('aevt'), fourcc('ansr'), factory('nullDescriptor').ptr, -1, 0,
                argtypes=(C.c_uint32, C.c_uint32, C.c_void_p, C.c_int16, C.c_int32))
            reply.put_param('----', self.result)
            return reply
        self.app = DEVONthink(terminology='dt4', sender=sender)
        self.old = DEVONthink(terminology='dt3', sender=sender)
        self.record = Record(self.app._bridge, id_spec('DTrc', 7))

    def assert_wire(self, event_id, parameters, *, direct=False):
        event = self.events[-1]
        source = json.loads((Path(__file__).resolve().parents[1] /
            'docs/compatibility/dictionaries.json').read_text())['dt4']['commands']['DTpa' + event_id]
        self.assertEqual(unpack(event.attribute('evcl')), EnumValue(source['event'][:4]))
        self.assertEqual(unpack(event.attribute('evid')), EnumValue(source['event'][4:]))
        self.assertEqual(source['direct'] is not None, direct)
        self.assertEqual(event.param('----') is not None, direct)
        self.assertEqual(event.count, len(parameters) + int(direct))
        for key, code in parameters.items():
            self.assertEqual(source['parameters'][key]['code'], code)
            self.assertIsNotNone(event.param(code))
        return event

    def test_all_named_mappings_text_style_and_zero_count(self):
        self.result = pack(0)
        self.assertEqual(self.app.mark(record=self.record, terms=[], as_='underline',
            case_insensitive=False, anchored=False, color='', comment=['', 'note']), 0)
        event = self.assert_wire('mk01', {'record': 'DTrc', 'strings': 'DTms', 'style': 'DTma',
            'caseInsensitive': 'DTmi', 'anchored': 'DTmn', 'color': 'DTmc', 'comments': 'DTco'})
        self.assertEqual(event.param('DTrc').type, fourcc('obj '))
        self.assertEqual(event.param('DTrc').data, self.record._spec.data)
        for code, expected in {'DTms': [], 'DTma': 'underline', 'DTmi': False,
                'DTmn': False, 'DTmc': '', 'DTco': ['', 'note']}.items():
            self.assertEqual(unpack(event.param(code)), expected)
        self.assertNotEqual(event.param('DTma').type, fourcc('enum'))
        self.assertEqual(event.param('DTms').type, fourcc('list'))

    def test_defaults_and_scalar_comment(self):
        self.result = pack(3)
        self.assertEqual(self.app.mark(record=self.record, terms=['cat']), 3)
        self.assert_wire('mk01', {'record': 'DTrc', 'strings': 'DTms'})
        self.app.mark(record=self.record, terms=['cat'], comment='')
        self.assertEqual(unpack(self.events[-1].param('DTco')), '')
        self.app.mark(record=self.record, terms=['Figure 3'], as_='link', first_occurrence=True,
                      to=self.record, destination_page=7)
        link_event = self.assert_wire('mk01', {'record': 'DTrc', 'strings': 'DTms', 'style': 'DTma',
                                               'firstOccurrence': 'DTm1', 'to': 'DTto', 'destinationPage': 'DTlp'})
        self.assertEqual(unpack(link_event.param('DTma')), 'link')
        self.assertIs(unpack(link_event.param('DTm1')), True)
        self.assertEqual(link_event.param('DTto').data, self.record._spec.data)
        self.assertEqual(unpack(link_event.param('DTlp')), 7)

    def test_required_named_fields_and_dt3_refusal_send_nothing(self):
        for kwargs in ({'record': self.record}, {'terms': []}, {'record': self.record, 'terms': None}):
            with self.assertRaises(TypeError):
                self.app.mark(**kwargs)
        with self.assertRaises(UnsupportedFeatureError):
            self.old.mark(record=self.record, terms=[])
        self.assertEqual(self.events, [])


if __name__ == "__main__":
    unittest.main()
