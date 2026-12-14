# `download_pdf_from_doi` (DEVONthink 4 only)

```python
download_pdf_from_doi(doi: str, *, to: Record | None = None, name: str | None = None, contact_email: str | None = None) -> Record | None
```

Returns the newly imported Record (bound to this client), or `None` for a
missing reply. The DOI may be bare, `doi:`-labelled, a doi.org address or within
text. `to` is a destination Record/group; omit it to use the default destination.
`name` defaults to the paper title. `contact_email` maps to `contactEmail` and is
required by Unpaywall for its lookup, even though the dictionary parameter is
optional. Optional `None` is omitted; empty strings are transmitted.

This performs network lookups through Unpaywall/CrossRef (or arXiv for an arXiv
DOI), downloads an open-access PDF and CREATES a record with resolved metadata.
An accessible destination, network access and a supporting DT4 edition are
needed. Open-access availability and live service behavior are not guaranteed.

## Example (manual, live side effects)

```python
from pydt4 import DEVONthink

app = DEVONthink(terminology="dt4")
record = app.download_pdf_from_doi("replace-with-a-real-doi", contact_email="you@example.org")
print(record)
```

Source: DEVONthink 4.4.2 installed scripting dictionary, normalized in
`docs/compatibility/dictionaries.json`. DEVONthink 3 raises
`UnsupportedFeatureError` before sending an event. Tests inject a native
descriptor sender only: no live application, UI, database, provider or edition
behavior is claimed as verified. The example is not executed by the tests.
