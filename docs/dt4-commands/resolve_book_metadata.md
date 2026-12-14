# resolve_book_metadata (DEVONthink 4)

```python
resolve_book_metadata(query: str | None = None, *, record: Record | None = None,
                      apply: bool | None = None, rename: bool | None = None,
                      api_key: str | None = None) -> dict[str, Any] | None
```

Resolves an ISBN or title/author query through book services. If the query is
omitted, the application extracts it from `record`. Providers include K10plus,
German National Library (ISBN only), Open Library and, when an API key is
supplied, Google Books. No real key is needed for offline tests.

```python
from pydt4 import DEVONthink

app = DEVONthink(terminology="dt4")
# Makes an online lookup when executed. Explicitly disable record mutations.
metadata = app.resolve_book_metadata("9780132350884", apply=False, rename=False)
```

Important: application defaults for `apply` and `rename` are both **true**.
When supplying a record, pass both as `False` for lookup without enrichment or
renaming. `None` omits optional arguments and keeps application defaults;
`False` and empty strings are sent unchanged. API keys are credentials: do not
log them. Python `api_key` maps normally to raw `key` (`DTky`). Other wire fields
are direct query, `record` (`DTrc`), `apply` (`DTap`), `rename` (`DTrn`), event
`DTpa/cdb4`.

Returns an application record-type dictionary or `None` for missing value.
Existing FourCC keys are preserved, e.g. `DNti` (title), `CHat` (authors),
`isbn` (ISBN-13), `DTpc` (page count), `conT` (provider), `pURL` (preview link).
An empty dictionary is not missing. Requires DT4 and working provider access;
edition/service/credential restrictions remain application-owned. DT3 rejects
before sending. Native-descriptor tests are offline: no book service, real API
key, metadata write or rename was exercised.
