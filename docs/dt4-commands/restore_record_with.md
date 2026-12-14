# restore_record_with (DEVONthink 4)

```python
restore_record_with(*, version: Record) -> bool
```

Restores a saved version of a record. `version` is required and keyword-only;
there is no direct operand. DEVONthink automatically retrieves the original
record corresponding to the supplied saved-version record.

```python
from pydt4 import DEVONthink

app = DEVONthink(terminology="dt4")
# Select a SAVED VERSION record, not the original record, before running this.
# This replaces the original record's contents with that saved version.
restored = app.restore_record_with(version=app.selected_records[0])
```

Returns `True` for success or `False` otherwise. Wire event: `DTpa/cda8`,
only named `version` (`vers`). This is a real content-restoring mutation when
executed, not a preview. Requires DT4, an accessible saved version and applicable
application permissions/features; no edition entitlement is established here.
DT3 rejects before sending. No external/AI service is requested by this wrapper.
Tests inject native descriptors only: no record or saved version was read,
restored or changed, and live application success is not claimed.
