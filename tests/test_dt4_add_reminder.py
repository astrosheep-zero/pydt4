"""Offline native descriptors only: no application or service is contacted."""
import ctypes as C
from datetime import datetime, timezone
import json
from pathlib import Path
import unittest

from pydt4 import DEVONthink, Record, Reminder, UnsupportedFeatureError
from pydt4.aevent import EnumValue, factory, fourcc, id_spec, pack, prop_spec, unpack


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
            'docs/compatibility/dictionaries.json').read_text())['dt4']['commands']['DTpacdA3']
        raw = self.app.terminology.commands['addReminderCmd']
        self.assertEqual(raw['AppleEventClassCode'] + raw['AppleEventCode'], source['event'])
        self.assertEqual({k: v['AppleEventCode'] for k, v in raw.get('Arguments', {}).items()},
                         {k: v['code'] for k, v in source['parameters'].items()})
        self.assertEqual(self.app.terminology.required_arguments.get('addReminderCmd', []),
                         [k for k, v in source['parameters'].items() if not v['optional']])


    def test_reminder_record_and_typed_reply(self):
        due = datetime(2030, 1, 2, 12, tzinfo=timezone.utc)
        target = Record(self.app._bridge, id_spec('DTrc', 7))
        self.response = id_spec('DTrm', 3, target._spec)
        props = {'schedule': 'once', 'due_date': due, 'alarm': 'alert',
                 'alarm_string': '', 'interval': 0, 'day_of_week': 'monday',
                 'week_of_month': 'first week', 'mask': 0}
        result = self.app.add_reminder(props, to=target)
        event = self.events[-1]
        self.assertEqual(unpack(event.attribute('evcl')), EnumValue('DTpa'))
        self.assertEqual(unpack(event.attribute('evid')), EnumValue('cdA3'))
        direct = event.param('----')
        self.assertEqual(direct.type, fourcc('reco'))
        self.assertIsNone(direct.keyword('usrf'))
        self.assertEqual(direct.keyword('DRdu').type, fourcc('ldt '))
        self.assertEqual(unpack(direct.keyword('DRdu')), due)
        for code, expected in [('DRsc', 'rds1'), ('DRal', 'ra27'), ('DRdw', 'rd02'), ('DRnw', 'rmw1')]:
            self.assertEqual(direct.keyword(code).type, fourcc('enum'))
            self.assertEqual(unpack(direct.keyword(code)), EnumValue(expected))
        self.assertEqual(unpack(direct.keyword('DRas')), '')
        self.assertEqual(unpack(direct.keyword('DTiv')), 0)
        self.assertEqual(unpack(direct.keyword('DRmc')), 0)
        self.assertEqual(event.param('DTto').data, target._spec.data)
        self.assertIsInstance(result, Reminder)
        self.assertIs(result._bridge, self.app._bridge)
        self.assertEqual(props['schedule'], 'once')
        self.assertIs(props['due_date'], due)

    def test_dt4_property_specifier_reply_is_typed(self):
        target = Record(self.app._bridge, id_spec('DTrc', 7))
        self.response = prop_spec('DTrm', target._spec)
        result = self.app.add_reminder({'schedule': 'once', 'due_date': datetime(2030, 1, 2)}, to=target)
        self.assertIsInstance(result, Reminder)
        self.assertIs(result._bridge, self.app._bridge)
        self.assertEqual(result._spec.data, self.response.data)
        def sender(event, timeout):
            if unpack(event.attribute('evid')) == EnumValue('getd'):
                code = event.param('----').coerce('reco').keyword('seld')
                self.response = EnumValue('rds1' if unpack(code) == EnumValue('DRsc') else 'ra00')
            return self.sender(event, timeout)
        self.app._bridge.sender = sender
        schedule = result.schedule
        self.assertEqual(schedule, 'once')
        self.assertEqual(result.alarm, 'no alarm')
        result.schedule = schedule
        self.assertEqual(unpack(self.events[-1].param('data')), EnumValue('rds1'))

    def test_enum_forms_missing_result_and_required_properties(self):
        target = Record(self.app._bridge, id_spec('DTrc', 7))
        self.response = EnumValue('msng')
        for schedule in ('once', 'rds1', EnumValue('rds1')):
            with self.subTest(schedule=schedule):
                result = self.app.add_reminder({'schedule_number': schedule,
                    'due_date': datetime(2030, 1, 2, tzinfo=timezone.utc)}, to=target)
                self.assertIsNone(result)
                self.assertEqual(unpack(self.events[-1].param('----').keyword('DRsc')), EnumValue('rds1'))
        count = len(self.events)
        for properties in ({}, {'schedule': 'once'}, {'due_date': None}):
            with self.assertRaises(TypeError): self.app.add_reminder(properties, to=target)
        with self.assertRaises(ValueError):
            self.app.add_reminder({'schedule': EnumValue('CGPT'), 'due_date': None}, to=target)
        self.assertEqual(len(self.events), count)

    def test_dt3_refuses_without_sending(self):
        app = DEVONthink(terminology='dt3', sender=self.sender)
        target = Record(app._bridge, id_spec('DTrc', 7))
        with self.assertRaises(UnsupportedFeatureError):
            app.add_reminder({'schedule': 'once', 'due_date': datetime(2030, 1, 2)}, to=target)
        self.assertEqual(self.events, [])
