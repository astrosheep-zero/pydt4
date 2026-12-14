# `get_front_matter` (DEVONthink 4.5+ only)

```python
get_front_matter(*, for_: str, from_: Record, default_value: Any = None) -> Any
```

Reads one key from a Markdown record’s front matter without modifying it.
If the key is absent, returns the supplied scalar default or `None` when no
default is supplied. Stored values can also be lists or dictionaries.

## Example (manual, live read)

```python
from pydt4 import DEVONthink

app = DEVONthink(terminology="dt4")
record = app.get_record_with_uuid("replace-with-a-record-uuid")
status = app.get_front_matter(for_="status", from_=record, default_value="draft")
print(status)
```

Source: DEVONthink 4.5 scripting dictionary ([normalized evidence](../compatibility/dictionaries.json)).
The DT3 profile raises `UnsupportedFeatureError` before sending an event.
The typed wrapper is not covered by the historical DT4 4.4.2 live matrix.
