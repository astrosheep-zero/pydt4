# get_chat_capabilities_for_engine (DT4)

```python
get_chat_capabilities_for_engine(engine: str | EnumValue, *, model: str) -> dict[str, Any] | None
```

Opt-in live usage (queries the application's model capabilities):

```python
from pydt4 import DEVONthink
app = DEVONthink(terminology='dt4')
capabilities = app.get_chat_capabilities_for_engine('Ollama', model='your-installed-model')
```

`engine` accepts a ChatEngine name, FourCC code (e.g. `OLMA`) or `EnumValue` from
`pydt4.aevent`; it is the direct argument. Required keyword-only `model` is sent as
`DTmd`, including an empty string. Event: `DTpa/cdb1`.

Returns a dictionary preserving native field-code keys, or `None` for a missing
result: `CHcw` (integer context window), `CHds` (deep search), `DTtn` (thinking),
`DTtl` (tool calls), `CHvi` (vision); the latter four are booleans. No friendly-key
renaming is performed. This is a capability query, not a chat-completion request.

DT4 only; DT3 raises `UnsupportedFeatureError` before sending. Available models and
features depend on the installed edition, configured engine and provider; this
wrapper does not guarantee service availability or entitlement. Tests use injected
native descriptors only; no application, provider/network or AI calls were made.
