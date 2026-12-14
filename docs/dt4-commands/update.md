# update (DEVONthink 4)

```python
update(*, record: Record, text: str | TextStorage | AEDescriptor,
       mode: str | EnumValue, url: str | None = None) -> bool
```

Updates the text of a plain/rich-text document, Markdown document, formatted
note or HTML page. `record`, `text`, and `mode` are required and keyword-only.
`mode` uses the client's `UpdateMode` domain: `"replacing"`, `"appending"`,
`"inserting"`, their FourCCs, or matching `EnumValue` instances.

```python
from pydt4 import DEVONthink

app = DEVONthink(terminology="dt4")
# Select a supported text record first. Running this modifies its contents.
updated = app.update(record=app.selected_records[0], text="\nReview note",
                     mode="appending")
```

Returns `True` or `False` as reported by the application. Rich `AEDescriptor`
values and `TextStorage` specifiers pass through the existing encoder without
coercion to strings. Python `text` maps to raw `text` (`DTwt`); `url` is optional
`pURL`, where `None` omits and `""` is sent unchanged. Other wire fields:
`record` (`DTrc`), `mode` (`DTmu`), event `DTpa/cda9`, no direct operand.

Actual insertion/conversion depends on the destination document: rich text,
Markdown and HTML have application-defined conversion and placement rules.
Revision-proof databases are not supported. This is a content mutation, not
a preview; requires DT4 and appropriate record permissions/features. DT3
rejects before sending. No AI/service request is added by this wrapper.
Tests use injected native descriptors only; no document, UI, conversion or
edition-specific live behavior was exercised.
