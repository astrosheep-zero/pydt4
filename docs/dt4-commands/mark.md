# `mark` (DEVONthink 4 only)

```python
mark(*, record: Record, terms: list[str], as_: str | None = None, case_insensitive: bool | None = None, anchored: bool | None = None, color: str | None = None, comment: str | list[str] | None = None) -> int
```

Returns the integer number of marked or commented occurrences, including zero.
`terms` maps to raw `strings`, `as_` to text `style` (not an enum),
`case_insensitive` to `caseInsensitive`, and `comment` to `comments`. Comments
may be a single string or one per term. Optional `None` is omitted; empty lists,
empty strings and false booleans are sent.

This modifies the supplied document. Supports text-layer PDFs, rich text,
Markdown, HTML pages, formatted notes and web archives (main frame), but not
revision-proof databases. Styles are `highlight`, `underline`, `strikethrough`.
Existing markup is skipped; PDF comments can append to an existing annotation.
Color is a hex string and is ignored for Markdown. No external service is
documented; an editable supported record and a supporting DT4 edition are needed.

## Example (manual, live side effects)

```python
from pydt4 import DEVONthink

app = DEVONthink(terminology="dt4")
record = app.get_record_with_uuid("replace-with-an-editable-record-uuid")
count = app.mark(record=record, terms=["deep learning"], as_="underline")
print(count)
```

Source: DEVONthink 4.4.2 installed scripting dictionary, normalized in
`docs/compatibility/dictionaries.json`. DEVONthink 3 raises
`UnsupportedFeatureError` before sending an event. Tests inject a native
descriptor sender only: no live application, UI, database, provider or edition
behavior is claimed as verified. The example is not executed by the tests.
