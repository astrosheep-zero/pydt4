# get_chat_models_for_engine (DEVONthink 4)

```python
get_chat_models_for_engine(engine: str | EnumValue) -> list[str]
```

Retrieves the models supported by a chat engine. The required direct engine
uses the client's `ChatEngine` domain: a dictionary name such as `"ChatGPT"`,
a FourCC such as `"CGPT"`, or `EnumValue("CGPT")`. Invalid domains are rejected
without sending. An empty returned list is valid.

```python
from pydt4 import DEVONthink

app = DEVONthink(terminology="dt4")
models = app.get_chat_models_for_engine("ChatGPT")
print(models)
```

Wire event: `DTpa/cdb0`; enum direct operand, no named parameters. Returns a
Python list of model-name strings; this does not request a chat completion or
write a record. Availability can depend on the installed DT4 version, edition,
engine configuration and provider access. DT3 rejects before sending.
Verification is offline with an injected native descriptor sender: no provider
was contacted and no live model availability or network-free behavior is claimed.
