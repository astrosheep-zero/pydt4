# import_attachments (DT4)

```python
import_attachments(*, record: Record, to: Record | None = None) -> list[Record] | None
```

Opt-in live usage (creates database records):

```python
from pydt4 import DEVONthink
app = DEVONthink(terminology='dt4')
# Requires a selected email record; importing mutates the destination database.
email = app.selected_records[0]
attachments = app.import_attachments(record=email)
```

Both operands are named: required email `record` is `DTrc`, optional destination
group `to` is `DTto`; there is no direct argument. Event: `DTpa/cdA6` (capital `A`).
Omitting `to` (or passing `None`) uses the incoming group or the application's
group selector, so live use may show UI. Pass an explicit writable destination
Record to choose the group.

Returns imported attachment `Record` objects bound to the same client, an empty
list unchanged, or `None` for a missing result. DEVONthink retains the email's
creation and modification dates on the imported records.

DT4 only; DT3 raises `UnsupportedFeatureError` before sending. Requires an
accessible email and writable database under the installed edition's scripting
capabilities. No external/AI service is requested by this wrapper. Tests inject
native descriptors; no real email, import, UI or database mutation was exercised.
