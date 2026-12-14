"""Offline native descriptors only: no application or service is contacted."""
import ctypes as C
import json
from pathlib import Path
import unittest

from pydt4 import DEVONthink, Record, TextStorage, UnsupportedFeatureError
from pydt4.aevent import AEDescriptor, EnumValue, factory, fourcc, id_spec, pack, unpack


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
            'docs/compatibility/dictionaries.json').read_text())['dt4']['commands']['DTpacda9']
        raw = self.app.terminology.commands['updateCmd']
        self.assertEqual(raw['AppleEventClassCode'] + raw['AppleEventCode'], source['event'])
        self.assertEqual({k: v['AppleEventCode'] for k, v in raw.get('Arguments', {}).items()},
                         {k: v['code'] for k, v in source['parameters'].items()})
        self.assertEqual(self.app.terminology.required_arguments.get('updateCmd', []),
                         [k for k, v in source['parameters'].items() if not v['optional']])


    def test_named_plain_text_modes_url_and_boolean_reply(self):
        record = Record(self.app._bridge, id_spec('DTrc', 7))
        for mode in ('appending', 'UmAp', EnumValue('UmAp')):
            self.response = False
            self.assertIs(self.app.update(record=record, text='', mode=mode, url=''), False)
            event = self.events[-1]
            self.assertEqual(unpack(event.attribute('evcl')), EnumValue('DTpa'))
            self.assertEqual(unpack(event.attribute('evid')), EnumValue('cda9'))
            self.assertIsNone(event.param('----'))
            self.assertEqual(event.param('DTrc').data, record._spec.data)
            self.assertEqual(unpack(event.param('DTwt')), '')
            self.assertEqual(event.param('DTmu').type, fourcc('enum'))
            self.assertEqual(unpack(event.param('DTmu')), EnumValue('UmAp'))
            self.assertEqual(unpack(event.param('pURL')), '')

    def test_rich_descriptor_text_storage_passthrough_and_omission(self):
        record = Record(self.app._bridge, id_spec('DTrc', 7))
        rich = AEDescriptor.raw('RTF ', b'{\\rtf1 offline}')
        storage = TextStorage(self.app._bridge, id_spec('ctxt', 1, record._spec))
        self.response = True
        for text in (rich, storage):
            self.assertIs(self.app.update(record=record, text=text, mode='replacing'), True)
            descriptor = text._spec if isinstance(text, TextStorage) else text
            self.assertEqual(self.events[-1].param('DTwt').type, descriptor.type)
            self.assertEqual(self.events[-1].param('DTwt').data, descriptor.data)
            self.assertIsNone(self.events[-1].param('pURL'))
        count = len(self.events)
        with self.assertRaises(ValueError): self.app.update(record=record, text='x', mode=EnumValue('mkdn'))
        with self.assertRaises(TypeError): self.app.update(record=record, mode='inserting')
        self.assertEqual(len(self.events), count)

    def test_dt3_refuses_without_sending(self):
        app = DEVONthink(terminology='dt3', sender=self.sender)
        with self.assertRaises(UnsupportedFeatureError):
            app.update(record=Record(app._bridge, id_spec('DTrc', 7)), text='x', mode='appending')
        self.assertEqual(self.events, [])
