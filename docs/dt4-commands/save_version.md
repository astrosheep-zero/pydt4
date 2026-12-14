# `save_version` (DEVONthink 4 only)

```python
save_version(*, record: Record) -> Record | None
```

Returns the saved version as a Record bound to this client, or `None` for a
missing reply. `record` is required and keyword-only, not a direct operand.

This writes version history. Call it immediately BEFORE editing content, not
afterwards: DEVONthink automatically removes duplicate versions. The example
only saves a version; it does not edit the record. No external-service call is
documented. Requires an accessible record/database and a supporting DT4 edition;
offline verification does not establish actual version-history behavior.

## Example (manual, live side effects)

```python
from pydt4 import DEVONthink

app = DEVONthink(terminology="dt4")
record = app.get_record_with_uuid("replace-with-an-editable-record-uuid")
version = app.save_version(record=record)  # Save BEFORE making your intended content edit.
print(version)
```

Source: DEVONthink 4.4.2 installed scripting dictionary, normalized in
`docs/compatibility/dictionaries.json`. DEVONthink 3 raises
`UnsupportedFeatureError` before sending an event. Tests inject a native
descriptor sender only: no live application, UI, database, provider or edition
behavior is claimed as verified. The example is not executed by the tests.
