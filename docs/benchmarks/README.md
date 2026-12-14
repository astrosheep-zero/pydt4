# pydt4 0.2.0 timings

For side-by-side measurements, see [Python libraries and MCP servers](peers.md).
The tests below cover larger collections and writes.

The same 1,000 Markdown notes, in one group, read two ways:

![One name request per note vs one per group](names.png)

The loop asks DEVONthink for the collection size and makes 1,000 separate
name requests. The column read sends one Apple Event. Both returned the same
set of names. The dots show name requests only.

## Other reads and writes

Median wall time on an Apple M2 running macOS 27.2.1, Python 3.15.2 and
DEVONthink 4.5 Standard. Each row discards one warm-up and measures five
validated calls. [Raw samples in milliseconds](release.json).

| Operation | Records | Median |
| --- | ---: | ---: |
| SDK: loop over names | 1,000 | 16.68 s |
| SDK: name column | 1,000 | 16.42 ms |
| SDK: UUID, name and type columns | 1,000 | 59.76 ms |
| SDK: the same fields with `whose(Record.unread)` | 1,000 | 2.23 s |
| MCP: list the group with the same fields | 1,000 | 2.45 s |
| MCP: read a 10-character window from each note | 50 | 233 ms |
| MCP: change ratings | 200 | 2.15 s |
| MCP: add or remove a tag | 200 | 761 ms |

**Why the gap?** Separate column requests are fast on a stable collection.
But a filter can return different records on successive requests, even when
the count is unchanged. The filtered SDK read and MCP listing ask DEVONthink
for properties together so each UUID stays with its own fields. The app has
to assemble more data than the caller requested. This is slower than the old
column-based MCP listing; do not extrapolate the single-column time to MCP.

All notes matched the filter. The fixture contained short synthetic text;
a character window bounds the MCP response, not the underlying document read.
The MCP figures include handler dispatch, visibility checks, output validation,
JSON encoding and decoding. They exclude client startup, transport and AI
inference. Calls used an explicit database. Automatic rule hooks were off.
Ratings alternated between 4 and 5. Tag calls alternated between adding and
removing a tag. Write verification ran outside the timer.

## Reproduce

Use a **test session** of DEVONthink 4.5 with no open databases and no
enabled write rules. The script creates two temporary databases, writes
synthetic notes, imports a generated PDF, dispatches a rating event and
moves records between the databases. It closes its own databases and
removes their temporary directory. It does not edit rule definitions.

From the repository root, run:

```sh
python3 tests/live_release.py --live --records 1000
```

Add `--installed` to test an installed wheel instead of the checkout.
Use `--records 8` for a quick functional check. To run only the offline suite,
use `python3 -m unittest discover -s tests` with `uv` on your PATH.

The live run also checked name and UUID database selectors, tag preservation,
Unicode offsets, one content append, cross-database destination UUIDs,
PDF outline and page text. The native rule event returned normally; there
was no matching write rule. This does not verify a user-defined rule action.
Standard rejected setting **Exclude from Chat** with edition error `-4`,
so hiding a record was tested offline only. The script checks it live when
the edition allows the setting.
