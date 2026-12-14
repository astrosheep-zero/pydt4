# `download_image_for_prompt` (DEVONthink 4 only)

```python
download_image_for_prompt(prompt: str, *, image: bytes | str | None = None, engine: str | EnumValue | None = None, model: str | None = None, aspect_ratio: str | None = None, quality: str | None = None, seed: int | None = None) -> bytes | None
```

Returns image bytes, or `None` for a missing reply; it does not import a record.
`image` accepts bytes or a URL string without changing their descriptor shape.
`engine` uses the ImageEngine domain (name, code or EnumValue); `seed=0` is sent.
Optional `None` arguments are omitted. Aspect ratio, quality, model and image-input
support depend on the selected provider (for example, the dictionary limits model
selection to Ollama).

Calling this requests image generation through the configured provider and may
send the prompt/image externally and incur charges. Provider credentials,
DEVONthink edition/subscription and model support determine availability.

## Example (manual, live side effects)

```python
from pydt4 import DEVONthink

app = DEVONthink(terminology="dt4")
image = app.download_image_for_prompt("An orange cat in a cardboard box", engine="FluxPro", seed=0)
print(None if image is None else len(image))
```

Source: DEVONthink 4.4.2 installed scripting dictionary, normalized in
`docs/compatibility/dictionaries.json`. DEVONthink 3 raises
`UnsupportedFeatureError` before sending an event. Tests inject a native
descriptor sender only: no live application, UI, database, provider or edition
behavior is claimed as verified. The example is not executed by the tests.
