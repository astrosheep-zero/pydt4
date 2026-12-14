# `define_custom_metadata` (DEVONthink 4.5+ only)

```python
define_custom_metadata(
    identifier: str,
    *,
    as_: str | None = None,
    title: str | None = None,
    values: list[str] | None = None,
    format: str | None = None,
    currency: str | None = None,
) -> dict[str, Any] | None
```

Creates or updates an enabled definition in DEVONthink’s **Settings → Data**,
not a value on an individual record. `as_` is required for a new definition;
an existing definition’s type cannot be changed. DEVONthink normalizes the
identifier. `values` supplies set choices or string suggestions; `format`
and `currency` control display for supported types. Returns the definition or
`None` for a missing reply. Requires an edition that supports custom metadata.

## Example (manual, live side effects)

```python
from pydt4 import DEVONthink

app = DEVONthink(terminology="dt4")
definition = app.define_custom_metadata(
    "reviewstate", as_="set", title="Review State", values=["Draft", "Ready"]
)
print(definition)
```

Source: DEVONthink 4.5 scripting dictionary ([normalized evidence](../compatibility/dictionaries.json)).
The DT3 profile raises `UnsupportedFeatureError` before sending an event.
The typed wrapper is not covered by the historical DT4 4.4.2 live matrix.
