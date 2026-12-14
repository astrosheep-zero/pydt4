# `add_tags` (DEVONthink 4.5+ only)

```python
add_tags(tags: list[str], *, to: Record | list[Record]) -> bool
```

Adds tags to one or more records without replacing existing tags. DEVONthink
matches names using the database’s aliases and case-sensitivity settings, and
creates tags for unmatched names. Returns `True` if at least one record changed.

## Example (manual, live side effects)

```python
from pydt4 import DEVONthink

app = DEVONthink(terminology="dt4")
record = app.get_record_with_uuid("replace-with-a-record-uuid")
other = app.get_record_with_uuid("replace-with-a-second-record-uuid")
changed = app.add_tags(["to-review"], to=[record, other])
print(changed)
```

Source: DEVONthink 4.5 scripting dictionary ([normalized evidence](../compatibility/dictionaries.json)).
The DT3 profile raises `UnsupportedFeatureError` before sending an event.
The typed wrapper is not covered by the historical DT4 4.4.2 live matrix.
