# display_chat_dialog (DT4)

```python
display_chat_dialog(target: ThinkWindow | ThinkTab, *, prompt: str | None,
                    name: str | None = None, role: str | None = None,
                    model: str | None = None, engine: str | EnumValue | None = None,
                    temperature: float | None = None) -> str | None
```

Opt-in live usage (opens a dialog and can invoke a configured AI service):

```python
from pydt4 import DEVONthink
app = DEVONthink(terminology='dt4')
window = app.think_windows[0]  # requires an existing document window
response = app.display_chat_dialog(window, prompt='Summarize this document.', name='Summary')
```

Uses the selected text, otherwise the complete current document in the target tab/window.
Returns response text or `None` for a missing result. `prompt` is required even when
`None`: explicit `None` sends `EnumValue('msng')`, not an omitted parameter.
Other `None` arguments are omitted; empty strings and `temperature=0.0` are sent.
`name` maps to raw Cocoa `title` (`pnam`); the event is `DTpa/cdf0`.
`engine` accepts ChatEngine names, codes or `EnumValue` from `pydt4.aevent`.
Temperature is documented as 0–2. Omitted options retain application settings.

DT4 only; DT3 raises `UnsupportedFeatureError` before sending. The command may
require an eligible edition, configured provider/model, credentials, network access
and paid usage. Tests inject native Apple Event replies: no real dialog, AI response,
provider compatibility or edition entitlement has been exercised.
