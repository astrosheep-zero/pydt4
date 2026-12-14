# summarize_contents (DEVONthink 4)

```python
summarize_contents(*, records: list[Record], to: str | EnumValue,
                   in_: Record | None = None,
                   as_: str | EnumValue | None = None) -> Record | None
```

Creates a summary of the supplied records. All operands are named. `to` uses
the client's `SummaryType` domain; DEVONthink documents only `"markdown"`,
`"simple"` (plain text), and `"rich"` as supported for this command. The shared
enum still includes `sheet` for other commands; this wrapper does not remove
it globally or promise that this command supports it.

`as_` uses `SummaryStyle`, e.g. `"key points summary"`, `"list summary"`,
`"table summary"`, `"text summary"`, or `"custom summary"`. Names, FourCCs and
`EnumValue` are resolved within the correct per-client domains. Omit `as_` to
use application settings; omit `in_` for the current group of the database.

```python
from pydt4 import DEVONthink

app = DEVONthink(terminology="dt4")
# Select records first. Running this creates a document and may call an AI service.
summary = app.summarize_contents(
    records=list(app.selected_records), to="markdown", as_="key points summary",
)
```

Returns a `Record` attached to the same client, or `None` for missing value.
An empty `records` list is transmitted, leaving its validity to the application.
Wire event: `DTpa/cdA4`; `records` (`DTrs`), `to` (`DTto`), `in` (`DTin`),
`as` (`fltp`), no direct operand.

Requires DT4 and applicable edition/provider settings. It writes a summary
record and may send source contents to a configured AI provider, potentially
incurring fees. DT3 rejects before sending. Verification uses an injected native
sender only; no summary document, network/AI request or live service behavior
was produced or verified.
