# `add_front_matter` (DEVONthink 4.5+ only)

```python
add_front_matter(value: Any, *, for_: str, to: Record) -> bool
```

Adds or replaces one key in a Markdown record’s YAML or MultiMarkdown front matter.
Pass `None` or an empty string to remove the key. Returns `True` on success.
The dictionary excludes revision-proof databases.

## Example (manual, live side effects)

```python
from pydt4 import DEVONthink

app = DEVONthink(terminology="dt4")
record = app.get_record_with_uuid("replace-with-a-record-uuid")
changed = app.add_front_matter("draft", for_="status", to=record)
print(changed)
```

Source: DEVONthink 4.5 scripting dictionary ([normalized evidence](../compatibility/dictionaries.json)).
The DT3 profile raises `UnsupportedFeatureError` before sending an event.
The typed wrapper is not covered by the historical DT4 4.4.2 live matrix.
