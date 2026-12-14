# perform_chat_research (DEVONthink 4)

```python
perform_chat_research(query: str, *, sources: list[str],
                      maximum_results: int) -> list[dict[str, Any]] | None
```

Performs AI-enhanced research across local and online sources. All three
arguments are required. Documented sources are `"databases"`, `"arXiv"`,
`"PubMed"`, `"web"` and `"Wikipedia"`; common query operators include AND, OR,
NOT, phrases and parentheses. Empty strings/lists and zero are transmitted,
not silently omitted; the application determines their operational validity.

```python
from pydt4 import DEVONthink

app = DEVONthink(terminology="dt4")
# Running this may use an AI provider and external services.
results = app.perform_chat_research(
    "knowledge management", sources=["databases", "arXiv"], maximum_results=5,
)
```

Returns a list of application record-type dictionaries, `[]`, or `None` for
missing value. Existing FourCC result keys are preserved: `DNti` (title),
`DNtc` (text), `CHas` (abstract), `CHat` (authors), `pURL` (link). No friendly
field renaming is added. Wire event: `DTpa/cdaf`; direct query, `sources`
(`DTrs`), Python `maximum_results` maps to raw `maxResults` (`DTmr`).

Requires DT4 and whatever edition, AI configuration, credentials, service
availability and fees the application/provider requires. Research can send
query/context to configured services; do not treat local sources as a promise
of offline execution. DT3 rejects before sending. Tests inject a native sender;
no network, AI, paid request or live research was performed.
