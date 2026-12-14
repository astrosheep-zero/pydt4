# show_search (DT4)

```python
show_search(query: str | None = None, *, comparison: str | EnumValue | None = None,
            exclude_subgroups: bool | None = None) -> bool
```

Opt-in live usage (changes the application's search UI):

```python
from pydt4 import DEVONthink
app = DEVONthink(terminology='dt4')
succeeded = app.show_search('kind:pdf', comparison='no case', exclude_subgroups=False)
```

Performs search in the frontmost main window, opening a main window if none exists.
Unlike `search`, this returns a success boolean, not Record objects, and has no
`in_` scope parameter. Query syntax supports keys, operators and wildcards.
`None` omits query/options; `''` and `False` are sent explicitly. Application
defaults are no-case comparison and subgroups included.

`comparison` uses client-local SearchCompare names, codes or `EnumValue` from
`pydt4.aevent`: no case (`noca`), no umlauts (`noum`), fuzzy (`fuzz`), related
(`simi`). Event `DTpa/cdaa` sends `DTcp` and `DTqx` for the named options.

DT4 only; DT3 raises `UnsupportedFeatureError` before sending. Requires the
installed edition/application's scripting and search capabilities, but selects no
AI/provider service. Native-descriptor tests do not open windows, change UI or
claim live search/edition success.
