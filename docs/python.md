# Python SDK

Start with the [read-only examples](../README.md). The write examples below change records; try them in a scratch database. Later examples assume the same `app`, `db`, `folder` and `note` unless otherwise noted.

## Collections

- Fetch a property for the collection with `db.contents["name"]`. Iterating over the records and reading `r.name` sends a separate property request for each record.
- **Choose the right database collection**: Use `db.contents` for documents across the database or `db.root.children` for top-level children. `db.records` is deprecated and maps to DEVONthink's hidden top-level `DTrc` element.
- **Project search results & batch UUID lookups**: `search()`, `find_tags()`, `collection[0:5]`, and `app.get_records_with_uuids(uuids, in_=db)` return a `RecordList` (`list` subclass). `hits[["uuid", "name", "score"]]` or `records[["uuid", "plain_text"]]` fetches properties in pipelined waves while preserving order. When syncing against an external ID list where some items may have been deleted, `app.get_records_by_uuid(uuids, in_=db)` returns a `dict[str, Record | None]` with one entry per distinct requested UUID.
- **Read record metadata**: `rec.properties` returns the metadata DEVONthink supplies via `pALL`. `rec.get_properties([...])` selects fields and fetches explicitly requested content such as `plain_text` separately.
- **Batch updates**: `collection["unread"] = False` or `collection.unread = False` updates every matching record in a single call. Pair it with `.whose(...)` to target a subset.
- **Multi-column reads**: `collection[["name", "uuid"]]` reads columns in bulk. For filtered record selections, `.whose(...)[["name", "uuid"]]` reads properties together and uses pinned IDs for missing fields, so changes in membership cannot mix records. Unfiltered column reads are not a transaction: keep membership and order stable across columns, or use pinned records if another process is editing the collection.
- **Lazy lookups & slices**: `collection[0]`, `collection[-1]`, `collection[0:5]`, `collection.by_name("Inbox")`, `collection.by_id(uuid)`, and `collection.range(1, 10)` avoid pulling whole records upfront.
- **Composable `whose` filters**: Combine `==`, `!=`, `<`, `<=`, `>`, `>=`, `.contains(...)`, `.begins_with(...)`, and `.ends_with(...)` with `&` (AND), `|` (OR), and `~` (NOT).

## Creating, Searching, Classifying & Organizing Records

```python
from pathlib import Path
from pydt4 import DEVONthink

app = DEVONthink()
db = app.current_database

# Create a group path and a Markdown record inside it:
folder = app.create_location("/Projects/2026", in_=db)
note = app.create_record_with(
    {
        "name": "Architecture Notes",
        "type": "markdown",
        "plain_text": "# Summary\n\nFast native automation.",
        "tags": ["architecture", "macos"],
    },
    in_=folder,
)

assert note.type == "markdown"

# Import or index external files:
pdf_rec = app.import_path(Path("~/Downloads/paper.pdf").expanduser(), to=folder)

# Full-text search, AI classification, and similarity comparison:
hits = db.search("native automation", comparison="no_case")
proposals = app.classify(pdf_rec, in_=db)
similar = app.compare(record=pdf_rec, to=db)

# Give the same note a second location:
archive = app.create_location("/Archive", in_=db)
note.replicate(to=archive)
```

`create_record_with` accepts Pythonic `Record` attribute names (`plain_text`, `name`, `type`, `tags`, `comment`, `url`, `rating`, `label`, `unread`, `aliases`, `custom_meta_data`, `color`) as well as DEVONthink's spaced dictionary names (`"plain text"`). Enum arguments accept either DEVONthink labels (`"PDF document"`) or `snake_case` (`"no_case"`, `"markdown"`). Enum property reads (including columns) return canonical names as strings: compare with `"markdown"`, not `EnumValue("mkdn")`. Unknown codes still return `EnumValue`.

## OCR, Imprinting & Document Versions

```python
# OCR a local scan into a searchable PDF (Pro/Server):
scanned = app.ocr(file="/tmp/scan.png", to=folder, type="PDF document")

# Stamp an imprint onto a PDF (Pro/Server):
app.imprint(
    record=scanned,
    text="CONFIDENTIAL",
    font="Helvetica-Bold",
    size=24,
    position="center",
)

# Save and restore DEVONthink 4 document versions:
app.save_version(record=note)
versions = app.get_versions(record=note)
if versions:
    app.restore_record_with(version=versions[0])
```

## DEVONthink 4 AI, Summaries, Transcription & Academic Metadata

The 34 commands specific to DEVONthink 4 have [typed methods](compatibility/dt4-commands.md) (a `dt3` client raises `UnsupportedFeatureError` locally):

```python
# Summarize records or raw text:
summary_rec = app.summarize_contents(
    records=[note, pdf_rec],
    to="MARKDOWN",
    as_="key points summary",
    in_=folder,
)
tl_dr = app.summarize_text(note.plain_text, as_="list summary")

# Query configured chat engines (ChatGPT, Claude, Gemini, Ollama, Apple Intelligence, ...):
models = app.get_chat_models_for_engine("Claude")
reply = app.get_chat_response_for_message(
    "Extract three action items from this note.",
    record=note,
    engine="Claude",
    usage="auto",
)

# Transcribe audio/video/PDFs and resolve DOI / CrossRef / book metadata:
transcript = app.transcribe(record=pdf_rec, language="en")
doi_meta = app.resolve_doi_metadata("10.1038/nature14539")
papers = app.search_crossref("attention is all you need", maximum_results=5)
```

## Rich text (`TextStorage`)

Given an editable `rich_text_record` with at least three paragraphs:

```python
text = rich_text_record.text_storage

print(text.font, text.size, text.color)   # RGB list in 0..65535
span = text.paragraphs.range(1, 3)        # 1-based inclusive range
span.bold()
span.underline()
```

Supports `paragraphs`, `words`, `characters`, `attribute_runs`, `attachments`, and formatting commands (`bold`, `unbold`, `italicize`, `unitalicize`, `underline`, `ununderline`, `strike`, `unstrike`, `plain`, `reformat`, `scroll_to_visible`). For appending text via `app.make(...)`, use the top-level helper `insertion_loc(target, position="end")` (`"beginning"`, `"end"`, `"before"` or `"after"`) (`from pydt4 import insertion_loc`).

## Pure-String URL Builders (`x-devonthink://` & `x-devonthink-item://`)

Construct validated DEVONthink item links and command URLs as pure strings — works without launching DEVONthink:

```python
from pydt4 import item_link, command_url, search_url, create_markdown_url

# Item links (0-based page/line, 1-based row):
link = item_link("467CBE76-336A-49BC-9BA5-5EC78E443F0D", page=0, reveal=True)
# -> "x-devonthink-item://467CBE76-336A-49BC-9BA5-5EC78E443F0D?page=0&reveal=1"

# Directly from a Record:
rec_link = note.item_link(line=12, opentab=True)

# Command URLs (strict RFC percent-encoding):
md_url = create_markdown_url("# Clip\nHello", title="Quick Note", tags=["inbox", "clip"])
find_url = search_url("tag:macos kind:markdown", hide=False)
ws_url = command_url("open-workspace", name="Daily Review")
```

Also includes `reading_list_url`, `clip_url`, `note_url`, `create_text_url`, `create_html_url`, `create_formatted_note_url`, `create_pdf_url`, `create_rtf_url`, `create_web_archive_url`, `create_bookmark_url`, `create_group_url`, `open_workspace_url`, `preference_url`, `assistant_url`, and `purchase_url`.

## Installed Smart Rules, Scripts & Templates

```python
rules = app.smart_rules(include_details=True)
batches = app.batch_configurations()  # DEVONthink 4
inventory = app.automation_inventory()
script_info = app.inspect_automation_script("Menu/Comments/Add Selected Text to Comment.scpt")
```

- `smart_rules()` and `batch_configurations()` omit disabled items by default. Treat `risk_known=False` as incomplete risk metadata.
- `run_automation_script()` runs an installed AppleScript in-process with the host's permissions.
- `instantiate_template(path, to=folder)` imports static templates into `folder`; scripted `.templatescriptd` templates run in DEVONthink's current UI context.

## DEVONthink 4, DEVONthink 3 & Edition Support

`DEVONthink()` prefers DEVONthink 4 when installed and falls back to DEVONthink 3. Pin a version explicitly at any time:

```python
dt4 = DEVONthink(terminology="dt4")
dt3 = DEVONthink(terminology="dt3")
```

Key behavioral differences handled automatically:

- **Import / Index**: DEVONthink 4 removed the `type=` parameter on `import_path` and `index_path`; passing it on DT4 raises `UnsupportedFeatureError` locally.
- **Sheets**: DT4 `get_cell`, `set_cell`, `add_row`, and `delete_row` accept an explicit `target=` (`Record`, window, or tab). DT3 uses targetless current-sheet calls in the SDK. The MCP `dt_read_sheet` tool reads by UUID on both versions. `dt_edit_sheet` requires DT4.
- **Tag search**: DT4 `find_tags` requires an explicit `tags` list; DT3 allows omitting it.
- **Removed DT4 properties**: `Record.state_visibility` / `state_visible` and `Database.sync_group` raise `UnsupportedFeatureError` on DT4.

## Edition Gates (Standard vs Pro / Server)

- **DEVONthink 4 Standard** includes AppleScript automation, bulk record operations, smart groups and Smart Rules, batch processing, reminders, templates, document versioning, and local Compare and Classify.
- **DEVONthink 4 Pro and Server** add OCR, imprinting, transcription, custom metadata, Concordance, generative AI integration, and DEVONthink's built-in MCP server.

DEVONthink enforces edition requirements at runtime even when a command exists in its scripting dictionary; `pydt4` surfaces the app's error directly (for example, error `-4` for unavailable Pro commands). See the official [DEVONthink edition comparison](https://www.devontechnologies.com/apps/devonthink/editions).

## Moving from `pydt3`

Run old and new scripts in separate Python processes during migration. In the
[benchmark setup](benchmarks/peers.md), calling `app.get_record_with_uuid()` through
`pydt3` before a `pydt4` multi-column read could make the latter
time out (`-1712`).

- **Imports**: Switch imports to `from pydt4 import DEVONthink, Record` (`DEVONthink3` is kept as an alias). You can remove PyObjC and any JXA helper scripts.
- **Database lookup**: Replace `app.databases["MyDB"]` (which fails on DEVONthink 4) with `app.databases.by_name("MyDB")` or `app.databases.by_id(...)`.
- **Batch reads**: replace `[r.name for r in group.children]` with `group.children["name"]` and multi-field loops with `group.children[["uuid", "name", "record_type"]]`.
- **Use server-side filtering and batch writes**: Filter via `.whose(...)` and assign properties directly on the filtered collection.

## Error Handling

- **`AppleEventError`**: Base error exposing `.code`, `.symbol`, `.message`, `.event_class`, and `.event_id`.
- **`AppleEventPermissionError`** (subclass of `PermissionError`): macOS Automation permission denied or consent required (`-1743`, `-1744`).
- **`AppleEventTimeoutError`** (subclass of `TimeoutError`): Event timed out (`-1712`; adjust with `DEVONthink(timeout=120.0)`).
- **`AppleEventObjectNotFoundError`** (subclass of `LookupError`): Missing record, database, or index (`-1728`, `-1719`).
- **`UnsupportedFeatureError`** (subclass of `NotImplementedError`): Command, parameter, property, or enum unavailable on the active `dt3`/`dt4` profile.

For unit testing without DEVONthink installed, pass a fake transport via `DEVONthink(sender=...)`.
