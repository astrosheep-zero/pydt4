# get_metadata_of (DEVONthink 4)

```python
get_metadata_of(source: str | None = None, *, base_url: str | None = None,
                markdown: str | None = None) -> dict[str, Any] | None
```

Extracts metadata from supplied HTML or Markdown. This is separate from the
unchanged `get_metadata(for_=..., from_=..., default_value=...)` custom-field
API. HTML is the optional direct operand; Markdown is an independent named
argument. `None` omits each optional value; empty strings are sent unchanged.

```python
from pydt4 import DEVONthink

app = DEVONthink(terminology="dt4")
metadata = app.get_metadata_of(
    '<html><head><title>Example</title></head><body></body></html>',
    base_url="https://example.invalid/",
)
markdown_metadata = app.get_metadata_of(markdown="---\ntitle: Example\n---\n# Note")
```

Returns a dictionary with application-supplied keys/values, or `None` for
missing value; an empty dictionary is distinct from missing. No custom record
metadata is changed. Wire event: `DTpa/cda4`; direct HTML, `baseURL` (`DTbU`),
`markdown` (`mkdn`). Requires DT4; DT3 rejects before sending. The supplied source
is not a download request. Tests use injected native descriptors only and do
not claim live parsing, edition-specific behavior, or external-resource access.
