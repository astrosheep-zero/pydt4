# `perform_chat_skill` (DEVONthink 4 only)

```python
perform_chat_skill(*, name: str, message: str | None = None, record: Record | list[Record] | None = None, model: str | None = None, engine: str | EnumValue | None = None) -> str | None
```

Returns the skill reply as text, or `None` for a missing reply. `name` is
required and keyword-only, never a direct operand. Omit `message` to send only
the skill instructions. `record` accepts one Record or a list standing in for
the selection; the skill's scope controls access. `engine` is ChatEngine
(name/code/EnumValue). Optional `None` is omitted; empty values are sent.

This executes a configured skill in an isolated chat with its own scope and
tools. It may call external/paid AI services, use tools, and WRITE DATA. Inspect
the skill and destination before running the example. Credentials, model and
DEVONthink edition/subscription determine availability.

## Example (manual, live side effects)

```python
from pydt4 import DEVONthink

app = DEVONthink(terminology="dt4")
reply = app.perform_chat_skill(name="replace-with-a-configured-skill", message="Explain this topic")
print(reply)
```

Source: DEVONthink 4.4.2 installed scripting dictionary, normalized in
`docs/compatibility/dictionaries.json`. DEVONthink 3 raises
`UnsupportedFeatureError` before sending an event. Tests inject a native
descriptor sender only: no live application, UI, database, provider or edition
behavior is claimed as verified. The example is not executed by the tests.
