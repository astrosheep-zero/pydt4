# perform_batch_configuration (DT4)

```python
perform_batch_configuration(name: str, *, record: Record | list[Record]) -> bool
```

Opt-in live usage (executes the named configuration and can change documents):

```python
from pydt4 import DEVONthink
app = DEVONthink(terminology='dt4')
# Requires an existing configuration and selected records; inspect its actions first.
succeeded = app.perform_batch_configuration('My reviewed configuration', record=list(app.selected_records))
```

The configuration name is the direct argument; required keyword-only `record`
is `DTrc` and accepts either one Record or a list. An empty name/list is sent,
not omitted; application-level validity is left to DEVONthink. Event: `DTpa/cdb2`.
Returns the application's success boolean, preserving `False`.

DT4 only; DT3 raises `UnsupportedFeatureError` before sending. The installed
edition must support the intended batch processing actions. Actual effects,
including record mutations, scripts, external services or paid operations, depend
on the selected configuration; this wrapper does not restrict or simulate them.
Offline tests inject native descriptors and never execute a real configuration,
mutate a database, or establish live/edition/service success.
