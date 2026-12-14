# add_reminder (DEVONthink 4)

```python
add_reminder(properties: dict[str, Any], *, to: Record) -> Reminder | None
```

Adds a reminder to a record. Use Python `Reminder` property names, such as
`schedule`, `due_date`, `alarm`, `alarm_string`, `day_of_week`, `week_of_month`,
`interval`, and `mask` (also `masc`). Descriptor aliases such as `schedule_number`
are supported. `schedule` and `due_date` must be present. Datetimes use the
existing date encoder; enum properties accept dictionary names, FourCC codes,
or `EnumValue` from the appropriate per-client reminder domain.

```python
from datetime import datetime, timedelta, timezone
from pydt4 import DEVONthink

app = DEVONthink(terminology="dt4")
# Select a record in DEVONthink first. Running this schedules a real reminder.
reminder = app.add_reminder(
    {"schedule": "once", "due_date": datetime.now(timezone.utc) + timedelta(days=1),
     "alarm": "notification", "alarm_string": "Review this record"},
    to=app.selected_records[0],
)
```

Returns a `Reminder` attached to the same client, or `None` for missing value.
The property dictionary is encoded as an AE record with reminder property
FourCCs, not user-defined metadata; the supplied dictionary is not mutated.
Wire event: `DTpa/cdA3`, direct properties, named `to` (`DTto`).

This changes the record's reminders and can trigger future notifications or
other configured alarm actions. Requires DT4 and appropriate application
permissions/features; DT3 rejects before sending. Offline tests inject a native
descriptor sender: no reminder, UI, service, or edition behavior was exercised.
