# resolve_doi_metadata (DT4)

```python
resolve_doi_metadata(doi: str | None = None, *, record: Record | None = None,
                     apply: bool | None = None, rename: bool | None = None,
                     contact_email: str | None = None) -> dict[str, Any] | None
```

Opt-in live usage (makes external metadata requests):

```python
from pydt4 import DEVONthink
app = DEVONthink(terminology='dt4')
metadata = app.resolve_doi_metadata('10.1038/nphys1170', apply=False, rename=False)
```

Accepts bare/labelled DOI, doi.org address or text containing a DOI. When omitted,
DEVONthink reads the record's DOI custom metadata, then title, URL or text.
Optional `record` is the source and/or enrichment target. Omitted `apply` and
`rename` preserve application defaults: both are **true**, so supplying a record
can write custom metadata and rename it. Explicit `False` disables those actions.
Other `None` values omit parameters; empty strings remain values.

Event `DTpa/cdb3`: `record` → `DTrc`, `apply` → `DTap`, `rename` → `DTrn`,
`contact_email` → Cocoa `contactEmail` (`DTem`). Contact email is used for the
CrossRef polite pool and Unpaywall. Resolution uses CrossRef, doi.org for other
registration agencies (e.g. DataCite), and Unpaywall.

Returns a native-key dictionary or `None` for a missing result. Fields: `Ddoi`
DOI, `DNti` title, `CHat` author list, `DTyr` year, `DTjn` journal, `DTpb` publisher,
`issn`, `DTvl` volume, `DTiu` issue, `DTgp` pages, `DTwk` work type, `ldt ` date
(text; trailing space in the key), `CHas` abstract, `pURL` publisher URL, `DTpu`
PDF URL and `DTcq` citation. Other fields are text, with no friendly-key renaming.

DT4 only; DT3 raises `UnsupportedFeatureError` before sending. Live use depends
on the installed edition, network access and external-service availability; it is
not a paid/AI execution guarantee. Offline native-descriptor tests made no network
requests, database writes or live resolution/entitlement checks.
