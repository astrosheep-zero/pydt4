# `get_versions` (DEVONthink 4 only)

```python
get_versions(*, record: Record) -> list[Record] | None
```

Returns a list of Record objects sorted oldest first, or `None` for a missing
reply. An empty list remains empty. Returned versions keep the originating
client/terminology. `record` is required and keyword-only, not a direct operand.

This reads saved versions without changing contents or invoking an external
service. Requires an accessible record and DEVONthink 4 versioning support;
actual edition/database behavior is not established by the offline tests.

## Example (manual, live side effects)

```python
from pydt4 import DEVONthink

app = DEVONthink(terminology="dt4")
record = app.get_record_with_uuid("replace-with-an-existing-record-uuid")
versions = app.get_versions(record=record)
print(versions)
```

Source: DEVONthink 4.4.2 installed scripting dictionary, normalized in
`docs/compatibility/dictionaries.json`. DEVONthink 3 raises
`UnsupportedFeatureError` before sending an event. Tests inject a native
descriptor sender only: no live application, UI, database, provider or edition
behavior is claimed as verified. The example is not executed by the tests.
