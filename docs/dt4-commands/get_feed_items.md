# get_feed_items (DT4)

```python
get_feed_items(source: str, *, base_url: str | None = None) -> list[dict[str, Any]] | None
```

Opt-in live usage (parses supplied feed source in DEVONthink):

```python
from pydt4 import DEVONthink
app = DEVONthink(terminology='dt4')
items = app.get_feed_items('<rss version="2.0"><channel><title>Example</title></channel></rss>')
```

Parses RSS, RDF, JSON or Atom source; `source` is not a URL to fetch. Optional
`base_url` maps to raw `baseURL` (`DTbU`) for the feed URL. `None` omits it, while
empty source/base strings are sent unchanged. Event: `DTpa/cdA5` (capital `A`).

Returns a list of dictionaries preserving native feed-item field keys, or `None`
for a missing result. Fields are `DNti` title, `DNdc` description, `DNau` author,
`pURL` link, `DNtc` text content, `conT` HTML source, `guid` identifier, `DNlm`
last-modified text, `tags` array and `DNec` enclosures array. An empty list is
preserved. This command does not import feed items as database records.

DT4 only; DT3 raises `UnsupportedFeatureError` before sending. No AI/provider
configuration is part of this API; application/edition availability still governs
live use. Offline native-descriptor tests neither fetch feeds nor verify live
parsing or edition behavior.
