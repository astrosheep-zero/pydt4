# `remove_tags` (DEVONthink 4.5+ only)

```python
remove_tags(tags: list[str], *, from_: Record | list[Record]) -> bool
```

Removes the named tags from one or more records without changing other tags.
DEVONthink matches names using the database’s aliases and case-sensitivity
settings. Returns `True` if at least one record changed.

## Example (manual, live side effects)

```python
from pydt4 import DEVONthink

app = DEVONthink(terminology="dt4")
record = app.get_record_with_uuid("replace-with-a-record-uuid")
changed = app.remove_tags(["to-review"], from_=record)
print(changed)
```

Source: DEVONthink 4.5 scripting dictionary ([normalized evidence](../compatibility/dictionaries.json)).
The DT3 profile raises `UnsupportedFeatureError` before sending an event.
The typed wrapper is not covered by the historical DT4 4.4.2 live matrix.
