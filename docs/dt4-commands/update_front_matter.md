# `update_front_matter` (DEVONthink 4.5+ only)

```python
update_front_matter(*, record: Record, values: dict[str, Any]) -> bool
```

Updates multiple keys in a Markdown record’s YAML or MultiMarkdown front matter.
`None` or an empty string removes the corresponding key; omitted keys are left
alone. Returns `True` if the front matter changed. The dictionary excludes
revision-proof databases.

## Example (manual, live side effects)

```python
from pydt4 import DEVONthink

app = DEVONthink(terminology="dt4")
record = app.get_record_with_uuid("replace-with-a-record-uuid")
changed = app.update_front_matter(record=record, values={"status": "review", "draft": None})
print(changed)
```

Source: DEVONthink 4.5 scripting dictionary ([normalized evidence](../compatibility/dictionaries.json)).
The DT3 profile raises `UnsupportedFeatureError` before sending an event.
The typed wrapper is not covered by the historical DT4 4.4.2 live matrix.
