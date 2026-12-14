# search_crossref (DT4)

```python
search_crossref(query: str, *, maximum_results: int | None = None,
                contact_email: str | None = None) -> list[dict[str, Any]] | None
```

Opt-in live usage (sends a CrossRef query through DEVONthink):

```python
from pydt4 import DEVONthink
app = DEVONthink(terminology='dt4')
works = app.search_crossref('quantum optics', maximum_results=5)
```

Required query is direct. `maximum_results` maps to Cocoa `maxResults` (`DTmr`),
not `maximumResults`; DEVONthink documents default 20, maximum 100.
`contact_email` maps to `contactEmail` (`DTem`) for the CrossRef polite pool.
`None` omits options; empty strings and zero are sent, with application-level
validation left to DEVONthink. Event: `DTpa/cdb6`.

Returns native-key DOI metadata dictionaries, an empty list unchanged, or `None`
for a missing result. Keys: `Ddoi` DOI, `DNti` title, `CHat` author list, `DTyr`
year, `DTjn` journal, `DTpb` publisher, `issn`, `DTvl` volume, `DTiu` issue,
`DTgp` pages, `DTwk` work type, `ldt ` date (trailing space), `CHas` abstract,
`pURL` publisher URL, `DTpu` PDF URL and `DTcq` citation. Fields other than authors
are text. This search returns metadata, not database records, and does not apply
or rename anything.

DT4 only; DT3 raises `UnsupportedFeatureError` before sending. Live results
require network/external-service availability and an edition supporting this
command; no AI provider is selected here. Tests use injected native descriptors:
no CrossRef/network calls or live edition/service verification were performed.
