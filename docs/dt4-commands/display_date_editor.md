# display_date_editor (DEVONthink 4)

```python
display_date_editor(title: str | None = None, *,
                    default_date: datetime | None = None,
                    info: str | None = None) -> datetime | None
```

Displays DEVONthink's date editor and returns the entered `datetime`, or `None`
for missing value. `None` omits each optional argument; an empty title or info
string is sent unchanged. With no title, the application name is the default.
Dates use the SDK's existing datetime encoder/decoder.

```python
from datetime import datetime, timezone
from pydt4 import DEVONthink

app = DEVONthink(terminology="dt4")
# Running this opens a real dialog and waits for interaction.
chosen = app.display_date_editor(
    "Choose a review date", default_date=datetime.now(timezone.utc),
    info="Select the date to use.",
)
```

Wire event: `DTpa/cd9f`; direct title, `defaultDate` (`dfdt`), `info` (`info`).
This is an interactive UI command, not a database update or an external-service
request. DT4 and an interactive application session are required; no edition
entitlement is established here. DT3 rejects before sending. Tests use injected
native descriptors only: neither a dialog nor cancellation behavior was tested
live, and application errors retain the SDK's normal exception behavior.
