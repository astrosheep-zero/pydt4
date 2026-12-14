# `summarize_text` (DEVONthink 4 only)

```python
summarize_text(text: str, *, as_: str | EnumValue | None = None) -> str | None
```

Returns summary text or `None` for a missing reply; empty text stays empty.
`as_` uses SummaryStyle (name/code/EnumValue): list, key points, table, text or
custom summary. Optional `None` omits the style and uses application settings.
The event ID is case-sensitive `cdB0`.

Calling this invokes the configured summarization functionality; settings,
DEVONthink edition/subscription and provider availability control execution.
Depending on configuration it may send text to an external/paid AI service.
The wrapper does not create a database record or choose a provider for you.

## Example (manual, live side effects)

```python
from pydt4 import DEVONthink

app = DEVONthink(terminology="dt4")
summary = app.summarize_text("Replace this with the text to summarize.", as_="key points summary")
print(summary)
```

Source: DEVONthink 4.4.2 installed scripting dictionary, normalized in
`docs/compatibility/dictionaries.json`. DEVONthink 3 raises
`UnsupportedFeatureError` before sending an event. Tests inject a native
descriptor sender only: no live application, UI, database, provider or edition
behavior is claimed as verified. The example is not executed by the tests.
