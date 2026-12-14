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

    def test_full_wire_and_binary_reply(self):
        self.result = AEDescriptor.raw('****', b'\x89PNG\x00image')
        result = self.app.download_image_for_prompt('', image=b'\x00\xff', engine='FluxPro',
            model='', aspect_ratio='16:9', quality='hd', seed=0)
        self.assertEqual(result, b'\x89PNG\x00image')
        event = self.assert_wire('cda3', {'image': 'imaA', 'engine': 'DTeg', 'model': 'DTmd',
            'aspectRatio': 'ptar', 'quality': 'DTqa', 'seed': 'DTse'}, direct=True)
        self.assertEqual(unpack(event.param('----')), '')
        self.assertEqual(event.param('imaA').type, fourcc('tdta'))
        self.assertEqual(event.param('imaA').data, b'\x00\xff')
        self.assertEqual(event.param('DTeg').type, fourcc('enum'))
        for code, expected in {'DTeg': EnumValue('FlxP'), 'DTmd': '', 'ptar': '16:9',
                               'DTqa': 'hd', 'DTse': 0}.items():
            self.assertEqual(unpack(event.param(code)), expected)

    def test_optional_omission_text_image_and_enum_forms(self):
        for engine in ('FlxP', EnumValue('FlxP')):
            self.app.download_image_for_prompt('cat', image='https://example.invalid/cat.png', engine=engine)
            self.assertEqual(unpack(self.events[-1].param('imaA')), 'https://example.invalid/cat.png')
            self.assertEqual(unpack(self.events[-1].param('DTeg')), EnumValue('FlxP'))
        self.result = pack(EnumValue('msng'))
        self.assertIsNone(self.app.download_image_for_prompt('cat', image=None, seed=None))
        self.assert_wire('cda3', {}, direct=True)
        self.result = pack(b'')
        self.assertEqual(self.app.download_image_for_prompt('cat'), b'')

    def test_dt3_and_wrong_enum_send_nothing(self):
        for kwargs in ({}, {'engine': 'FluxPro'}):
            with self.assertRaises(UnsupportedFeatureError):
                self.old.download_image_for_prompt('cat', **kwargs)
        with self.assertRaises(ValueError):
            self.app.download_image_for_prompt('cat', engine='Claude')
        self.assertEqual(self.events, [])


if __name__ == "__main__":
    unittest.main()
