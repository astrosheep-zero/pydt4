# lookup_records_with_content_hash (DEVONthink 4)

```python
lookup_records_with_content_hash(content_hash: str, *,
                                 in_: Database | None = None) -> list[Record] | None
```

Finds records with the specified content hash. `in_` is a database specifier,
not its root group. Omit it (or pass `None`) to use the current database.
An empty content-hash string is transmitted unchanged.

```python
from pydt4 import DEVONthink

app = DEVONthink(terminology="dt4")
source = app.selected_records[0]  # Select a record in DEVONthink first.
matches = app.lookup_records_with_content_hash(source.content_hash, in_=app.databases[0])
```

Returns a list of `Record` objects bound to the originating client, an empty
list if returned by the application, or `None` for missing value. These results
are distinct. Wire event: `DTpa/cd9e`; direct hash, database `in` (`DTin`).
This is a database lookup, with no requested mutation, UI or AI/service work.
Requires an available database and DT4; no edition entitlement is established.
DT3 rejects before sending. Verification uses an injected native descriptor
sender only; no user database was accessed or modified during testing.
