# `get_chat_response_for_message` (DEVONthink 4 only)

```python
get_chat_response_for_message(message: str | dict[str, Any] | list[dict[str, Any]], *, record: Record | list[Record] | None = None, mode: str | None = None, image: bytes | None = None, url: str | None = None, model: str | None = None, role: str | None = None, engine: str | EnumValue | None = None, temperature: float | None = None, thinking: bool | None = None, tool_calls: bool | None = None, usage: str | EnumValue | None = None, as_: str | None = None) -> str | list[Any] | dict[str, Any] | bytes | None
```

Returns text/HTML, a list, a dictionary, binary data (such as PDF), or `None`,
as selected by `as_` (`text`, `JSON`, `HTML`, `PDF`, `message` or `raw`). Dictionary
messages use ordinary Python dicts; record arguments retain their object
specifiers. Dynamic reply keys are not renamed. `tool_calls` maps to raw
`toolcalls`; `as_` maps to raw `filetype` and is text, not an enum.
`engine` uses ChatEngine and `usage` uses ChatUsage (names, codes or EnumValue).
Optional `None` is omitted; `False`, `0`, empty messages and record lists are sent.

This invokes a configured AI provider and may transmit documents, prompts,
images or URLs externally and incur charges. Tools/settings can enable web,
Wikipedia or PubMed searches. The dictionary says a supplied record takes
precedence over image/URL inputs and requires a text prompt; image/URL inputs
disable those searches. Provider, model, DEVONthink edition/subscription and
credentials determine availability. Disabling tools is not a no-network mode.

## Example (manual, live side effects)

```python
from pydt4 import DEVONthink

app = DEVONthink(terminology="dt4")
response = app.get_chat_response_for_message("Explain a binary search", tool_calls=False, as_="text")
print(response)
```

Source: DEVONthink 4.4.2 installed scripting dictionary, normalized in
`docs/compatibility/dictionaries.json`. DEVONthink 3 raises
`UnsupportedFeatureError` before sending an event. Tests inject a native
descriptor sender only: no live application, UI, database, provider or edition
behavior is claimed as verified. The example is not executed by the tests.
