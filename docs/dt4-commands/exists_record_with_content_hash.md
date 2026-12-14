# `exists_record_with_content_hash` (DEVONthink 4 only)

```python
exists_record_with_content_hash(content_hash: str, *, in_: Database | None = None) -> bool
```

Returns `bool`, preserving `False` when no matching record exists.
`in_` is a Database (not its root Record); omit it or pass `None` to use the
current database. The wrapper does not compute the hash.

This is a read-only database lookup, with no documented external-service call.
An open database and a DEVONthink 4 edition supporting the command are needed.

## Example (manual, live side effects)

```python
from pydt4 import DEVONthink

app = DEVONthink(terminology="dt4")
exists = app.exists_record_with_content_hash("replace-with-a-content-hash")
print(exists)
```

Source: DEVONthink 4.4.2 installed scripting dictionary, normalized in
`docs/compatibility/dictionaries.json`. DEVONthink 3 raises
`UnsupportedFeatureError` before sending an event. Tests inject a native
descriptor sender only: no live application, UI, database, provider or edition
behavior is claimed as verified. The example is not executed by the tests.
