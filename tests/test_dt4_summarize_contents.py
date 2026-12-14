"""Offline native descriptors only: no application or service is contacted."""
import ctypes as C
import json
from pathlib import Path
import unittest

from pydt4 import DEVONthink, Record, UnsupportedFeatureError
from pydt4.aevent import EnumValue, factory, fourcc, id_spec, pack, unpack


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.response = None
        self.app = DEVONthink(terminology='dt4', sender=self.sender)

    def sender(self, event, timeout):
        self.events.append(event)
        reply = factory('appleEventWithEventClass:eventID:targetDescriptor:returnID:transactionID:',
            fourcc('aevt'), fourcc('ansr'), factory('nullDescriptor').ptr, -1, 0,
            argtypes=(C.c_uint32, C.c_uint32, C.c_void_p, C.c_int16, C.c_int32))
        reply.put_param('----', pack(self.response))
        return reply

    def test_normalized_dictionary_contract(self):
        source = json.loads((Path(__file__).resolve().parents[1] /
            'docs/compatibility/dictionaries.json').read_text())['dt4']['commands']['DTpacdA4']
        raw = self.app.terminology.commands['summarizeContentsCmd']
        self.assertEqual(raw['AppleEventClassCode'] + raw['AppleEventCode'], source['event'])
        self.assertEqual({k: v['AppleEventCode'] for k, v in raw.get('Arguments', {}).items()},
                         {k: v['code'] for k, v in source['parameters'].items()})
        self.assertEqual(self.app.terminology.required_arguments.get('summarizeContentsCmd', []),
                         [k for k, v in source['parameters'].items() if not v['optional']])


    def test_record_list_destination_summary_enums_and_typed_reply(self):
        record = Record(self.app._bridge, id_spec('DTrc', 7))
        destination = Record(self.app._bridge, id_spec('DTrc', 8))
        self.response = id_spec('DTrc', 9)
        result = self.app.summarize_contents(records=[record], to='markdown', in_=destination, as_='key points summary')
        event = self.events[-1]
        self.assertEqual(unpack(event.attribute('evcl')), EnumValue('DTpa'))
        self.assertEqual(unpack(event.attribute('evid')), EnumValue('cdA4'))
        self.assertIsNone(event.param('----'))
        self.assertEqual(event.param('DTrs').type, fourcc('list'))
        self.assertEqual(event.param('DTrs').item(1).data, record._spec.data)
        self.assertEqual(event.param('DTin').data, destination._spec.data)
        self.assertEqual(unpack(event.param('DTto')), EnumValue('mkdn'))
        self.assertEqual(unpack(event.param('fltp')), EnumValue('SfKy'))
        self.assertIsInstance(result, Record)
        self.assertIs(result._bridge, self.app._bridge)

    def test_empty_records_enum_forms_omission_and_missing_result(self):
        self.response = EnumValue('msng')
        for type_, style in (('simple', 'text summary'), ('ctp1', 'SfTx'), (EnumValue('ctp1'), EnumValue('SfTx'))):
            self.assertIsNone(self.app.summarize_contents(records=[], to=type_, as_=style))
            self.assertEqual(unpack(self.events[-1].param('DTrs')), [])
            self.assertEqual(unpack(self.events[-1].param('DTto')), EnumValue('ctp1'))
            self.assertEqual(unpack(self.events[-1].param('fltp')), EnumValue('SfTx'))
        self.app.summarize_contents(records=[], to='rich')
        for code in ('DTin', 'fltp'): self.assertIsNone(self.events[-1].param(code))
        count = len(self.events)
        with self.assertRaises(ValueError): self.app.summarize_contents(records=[], to=EnumValue('SfTx'))
        with self.assertRaises(ValueError): self.app.summarize_contents(records=[], to='rich', as_=EnumValue('mkdn'))
        with self.assertRaises(TypeError): self.app.summarize_contents(records=[])
        self.assertEqual(len(self.events), count)

    def test_dt3_refuses_without_sending(self):
        app = DEVONthink(terminology='dt3', sender=self.sender)
        for format_ in ('markdown', 'simple'):
            with self.subTest(format=format_), self.assertRaises(UnsupportedFeatureError):
                app.summarize_contents(records=[], to=format_)
        self.assertEqual(self.events, [])
