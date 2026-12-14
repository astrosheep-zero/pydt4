# Reading DEVONthink notes from Python and MCP

Given ten UUIDs, how long does it take to get all ten note bodies back?

![Median time for ten bodies on a common linear scale. Values in the tables below.](peers.png)

These are short Markdown notes. The time spent getting data out of the app
matters more here than the amount of text. For larger collections, filters
and writes, see the [separate 1,000-note run](README.md).

## Python

Median wall time in milliseconds. Both collection tests start with a group
reference. Body reads start with UUID strings, not cached record objects.

| Library | 100 titles | 100 UUID/title pairs | 1 body | 10 bodies |
| --- | ---: | ---: | ---: | ---: |
| pydt4 0.2.0 | 16.4 | 16.7 | 33.2 | 33.0 |
| appscript 1.5.0 | 16.6 | 33.4 | 33.3 | 333.1 |
| PyObjC ScriptingBridge 13.1 | 16.6 | 33.6 | 33.2 | 333.3 |
| py-applescript 1.0.3 | 16.6 | 32.5 | 33.2 | 333.4 |
| pydt3 0.1.0 | 3,350.0 | 5,017.5 | 50.0 | 500.3 |

For one body, `pydt4` and the three general-purpose bridges took about
33 ms each. The difference shows up when the caller already has a list of
UUIDs. `pydt4` can queue the lookups and read the text column:

```python
texts = app.get_records_with_uuids(ids)["plain_text"]
```

The other adapters look up each UUID and read its text before moving to the
next one. For titles and UUIDs, appscript and ScriptingBridge request entire
columns, and py-applescript runs precompiled handlers. No records changed
between the two column reads.

**Compared with [pydt3](https://github.com/astrosheep-zero/devonthink-python):**
reading 100 UUID/title pairs took 16.7 ms instead of 5.02 s. The older library
exposes individual record properties but no equivalent column projection.
Its constructor targets DEVONthink 3 by name. The adapter changes the target
and registers the same class map for DEVONthink 4; the library's JXA helper
and record accessors are unchanged. This compares libraries, not app versions.

## MCP over stdio

Median wall time in milliseconds, including the round trip to a running server
and decoding the response. Each search requested `name:Xenofoil` in the test
database and returned the same ten UUID/title pairs.

| Server | Search, 10 hits | 1 body | 10 bodies |
| --- | ---: | ---: | ---: |
| pydt4-mcp 0.2.0 | 91.9 | 82.4 | 84.6 |
| [dvcrn/mcp-server-devonthink](https://github.com/dvcrn/mcp-server-devonthink) 1.10.0 | 2,741.4 | 217.9 | 2,149.4 |
| [Hellblazer/dt-mcp](https://github.com/Hellblazer/dt-mcp/tree/68d3ebd9c83091a7fa05c311f8bf4e7a18e302f2) 2.1.0 | 1,866.9 | 484.4 | 1,566.4 |

The requested result was the same, but the servers do different work:

- `pydt4-mcp` uses `dt_search_records` and `dt_read_records` with explicit
  fields and default visibility checks. All ten bodies fit in one call.
- `mcp-server-devonthink` uses `search` and one `get_record_content` per UUID.
  The client issues those ten calls sequentially, not concurrently.
- `dt-mcp` uses `search_devonthink`, `read_document` and `batch_read_documents`.
  Its batch tool runs the individual reads concurrently and returns metadata
  along with the text.

Both Node servers return additional search fields. The timings include that
work and any `osascript` processes started by a tool. They exclude server
startup, MCP initialization and model inference.

## How the projects were chosen

On 2026-12-14, the two highest-starred projects in a [GitHub repository search
for `devonthink mcp`](https://github.com/search?q=devonthink+mcp&type=repositories&s=stars&o=desc)
were dvcrn's (105 stars) and Hellblazer's (7). The next had 5.

Beyond `pydt3`, we used general Python automation libraries with a working
DEVONthink interface. Among the bridges checked, PyPI Stats reported the most
downloads in its `last_month` window for
[ScriptingBridge](https://pypistats.org/api/packages/pyobjc-framework-scriptingbridge/recent)
(119,107), [appscript](https://pypistats.org/api/packages/appscript/recent)
(43,278) and [py-applescript](https://pypistats.org/api/packages/py-applescript/recent)
(28,566). These are package-wide downloads, including dependencies. Neither
download counts nor stars tell us how many people use a project with DEVONthink.

## Reproduce

Apple M2, macOS 27.2.1, DEVONthink 4.5 Standard, Python 3.12.11, Node 26.10.0.
The [runner](../../tests/live_peers.py) created 100 notes in one temporary
group. Each body contained `Sample 文` followed by a space and its number.
Every adapter used the same notes. SDKs ran one at a time in table order;
the three MCP servers rotated starting order each round. Each cell drops one
warm-up and reports the median of five runs. Validation compared all titles,
UUID/title pairs or complete bodies outside the timer, including the warm-up.
[Raw samples in milliseconds](peers.json).

Use an isolated macOS test session with DEVONthink 4 running, no open databases
and no enabled write rules. Check that AppleScript application ID `DNtp` points
to version 4 if both versions are installed. The test runs third-party code
with Automation access. Review it first. Both Node servers need permission to
start child processes. The runner creates and removes two temporary databases;
the second stays empty.

From the repository root, with `uv`, Git, Node and npm installed:

```sh
peers=$(mktemp -d)
uv venv --python 3.12 "$peers/v"
uv pip install --python "$peers/v/bin/python" pydt3==0.1.0 appscript==1.5.0 \
  pyobjc-framework-ScriptingBridge==13.1 py-applescript==1.0.3
npm install --prefix "$peers/dv" --ignore-scripts --omit=dev mcp-server-devonthink@1.10.0
git clone https://github.com/Hellblazer/dt-mcp.git "$peers/hell"
git -C "$peers/hell" checkout 68d3ebd9c83091a7fa05c311f8bf4e7a18e302f2
npm ci --prefix "$peers/hell" --ignore-scripts --omit=dev
"$peers/v/bin/python" tests/live_peers.py --live --peers "$peers" > "$peers/results.json"
```
