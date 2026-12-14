# pydt4

A Python library and MCP server for DEVONthink 3 and 4 on macOS.

```python
from pydt4 import DEVONthink, Record

app = DEVONthink()
db = app.current_database

papers = db.contents.whose(Record.unread & Record.name.contains("transformer"))
for paper in papers[["name", "uuid"]]:
    print(paper["name"], paper["uuid"])
```

DEVONthink evaluates the filter. Python gets a list of dictionaries. You can also
work with individual records, edit Sheets, run installed Smart Rules, and read
PDF pages through the included MCP server.

`pydt4` uses `ctypes` to send Apple Events directly to the app. It doesn't turn
Python calls into AppleScript strings or start an `osascript` process. There are
no third-party runtime dependencies.

## Install

```sh
python3 -m pip install https://github.com/astrosheep-zero/pydt4/releases/download/v0.2.0/pydt4-0.2.0-py3-none-any.whl
```

You'll need Python 3.10 or later and a local copy of DEVONthink. Open a database
before running the examples. The first time you run a script, macOS may ask
whether your terminal or IDE can control DEVONthink. If the prompt doesn't
appear, see [Automation permissions](https://github.com/astrosheep-zero/pydt4/blob/main/docs/permissions.md).

If both versions are installed, `DEVONthink()` chooses version 4. Use
`DEVONthink(terminology="dt3")` to connect to version 3 instead.

## Reading a collection

For a list of titles, ask for the entire column:

```python
names = db.contents["name"]             # All documents in the database
at_root = db.root.children["name"]      # Only the top level
```

`[r.name for r in db.contents]` reads the same titles, but each `r.name` is a
round trip to DEVONthink. `db.contents["name"]` takes one Apple Event.

![Reading the names of 1,000 Markdown notes with a loop and a column request](https://raw.githubusercontent.com/astrosheep-zero/pydt4/main/docs/benchmarks/names.png)

This measures one SDK property, not full records or MCP requests. See the
[measurements and test script](https://github.com/astrosheep-zero/pydt4/blob/main/docs/benchmarks/README.md)
for filtered collections, text reads and writes.

[Read timings for five Python libraries and three MCP servers](https://github.com/astrosheep-zero/pydt4/blob/main/docs/benchmarks/peers.md)
include the same UUID lookups with `pydt3` and `pydt4`.

## Searching and following links

Use `search()` for DEVONthink's query language. Slicing the results first keeps
property reads to the hits you want. This prints the ten highest-ranked matches
with links you can paste into a note:

```python
from pydt4 import DEVONthink, item_link

app = DEVONthink()
hits = app.current_database.search("kind:pdf item:unread")
for hit in hits[:10][["uuid", "name", "score"]]:
    print(hit["score"], hit["name"], item_link(hit["uuid"]))
```

For a list of UUIDs from another system, use `app.get_records_by_uuid(ids)`.
The result maps each UUID to a record or `None` if it wasn't found. If you
only need the records that still exist, `app.get_records_with_uuids(ids)`
returns a list in request order.

More examples: [Python recipes](https://github.com/astrosheep-zero/pydt4/blob/main/docs/python.md)
· [Item links and command URLs](https://github.com/astrosheep-zero/pydt4/blob/main/docs/urls.md)
· [DEVONthink 4 commands](https://github.com/astrosheep-zero/pydt4/blob/main/docs/compatibility/dt4-commands.md)

## Connecting an MCP client

The same package installs `pydt4-mcp`. For a client that launches a local
server over stdio, find the executable with `command -v pydt4-mcp` and use its
absolute path in your client configuration:

```json
{
  "mcpServers": {
    "devonthink": {
      "command": "/path/to/venv/bin/pydt4-mcp"
    }
  }
}
```

For Streamable HTTP, start the server from a terminal with Automation access:

```sh
pydt4-mcp --http 127.0.0.1:8765
```

Connect to `http://127.0.0.1:8765/mcp`. Loopback accepts unauthenticated
requests by default. Set `MCP_BEARER_TOKEN` in the server environment and
configure the same token in your client to restrict local access.

Try a read-only request first:

> Find unread PDFs about transformers. Show the title and DEVONthink link for
> each of the first five results. Don't modify anything.

The server exposes 61 tools. For example, `dt_get_pdf_outline` lists bookmarks
and `dt_read_pdf_pages` reads the pages you choose. `dt_read_sheet` returns
cells rather than a delimited text export. Every successful call has a
`structuredContent` object, so programs can pass IDs between calls directly.

**Access and writes.** Only connect clients you trust. The server can change
records and run installed scripts. On DEVONthink 4 it respects **Exclude from
Chat** by default, including exclusions on parent groups. DEVONthink 3 has no
equivalent setting. The server does not redact text inside visible records.

External writes don't automatically trigger every Smart Rule. Start the server
with `--auto-smart-rules` to send events for supported changes, such as adding
a tag or changing a rating. Leave it off if your client runs rules explicitly.

The [MCP guide](https://github.com/astrosheep-zero/pydt4/blob/main/docs/mcp.md)
covers client setup, all tools, partial writes and an example that moves
records before tagging them.

## Editions

This is an independent project. DEVONthink determines which commands your
edition can run. For example, OCR and transcription require Pro or Server.
If you want an in-app MCP server with optional PII redaction and interactive
MCP Apps, see [DEVONthink's built-in server](https://www.devontechnologies.com/apps/devonthink/ai).

## Development

From a checkout on macOS, with `uv` available for the wheel tests:

```sh
python3 -m unittest discover -s tests
```

The default suite doesn't launch DEVONthink. The
[live checks](https://github.com/astrosheep-zero/pydt4/blob/main/docs/benchmarks/README.md)
require a separate test session and create temporary databases.

## License

[MIT](https://github.com/astrosheep-zero/pydt4/blob/main/LICENSE)
