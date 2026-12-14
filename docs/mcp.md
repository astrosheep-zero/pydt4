# pydt4-mcp

The server runs on macOS alongside DEVONthink. Start with stdio. Use HTTP when several clients need to share one process or when the client cannot obtain macOS Automation permission.

See [Automation permissions](permissions.md) for macOS setup. Review [what the server can access](#smart-rules-scripts-and-privacy) before connecting a client.

## Running from the command line

```bash
# stdio transport (default)
pydt4-mcp
python -m pydt4.mcp

# Target DEVONthink 3 explicitly even when DEVONthink 4 is installed
pydt4-mcp --terminology dt3

# Streamable HTTP on localhost (Bearer token optional on loopback, required elsewhere)
pydt4-mcp --http 127.0.0.1:8765 --bearer-token "replace-with-a-secret"
```

`--bearer-token` requires `--http`. Prefer the `MCP_BEARER_TOKEN` environment variable to keep the token out of shell history. HTTP is unencrypted; keep it on loopback unless you provide a secure transport. `--include-excluded` opts out of the DT4 Exclude from Chat visibility policy (not text redaction). Leave it off unless clients should see excluded records and databases.

You can also configure these options with environment variables:

- `PYDT4_MCP_TERMINOLOGY=auto|dt3|dt4` — default target app (`--terminology` takes precedence; `auto` prefers DEVONthink 4 when installed).
- `PYDT4_MCP_AUTO_SMART_RULES=1` or `PYDT4_MCP_SMART_RULES=1/on/true/yes` enables automatic Smart Rule hooks. `PYDT4_MCP_DISABLE_SMART_RULES=1` or `PYDT4_MCP_SMART_RULES=0/off/false` takes precedence over environment opt-ins.
- `MCP_BEARER_TOKEN` — default Bearer token for `--http` mode.

## Client configuration

Use the full path to `pydt4-mcp` (find it with `which pydt4-mcp`, or point to your virtualenv's `bin/pydt4-mcp`) if your desktop client does not inherit your shell `PATH`.

### Claude Desktop (`~/Library/Application Support/Claude/claude_desktop_config.json`)

Default (auto-selects DEVONthink 4, falls back to DEVONthink 3):

```json
{
  "mcpServers": {
    "devonthink": {
      "command": "/path/to/bin/pydt4-mcp"
    }
  }
}
```

Pinned to DEVONthink 3 (useful if both DEVONthink 4 and 3 are installed):

```json
{
  "mcpServers": {
    "devonthink3": {
      "command": "/path/to/bin/pydt4-mcp",
      "args": ["--terminology", "dt3"]
    }
  }
}
```

### Cursor (`.cursor/mcp.json`)

Using stdio:

```json
{
  "mcpServers": {
    "devonthink": {
      "command": "/path/to/bin/pydt4-mcp",
      "args": ["--terminology", "auto"]
    }
  }
}
```

Using local Streamable HTTP (handy if your GUI client is blocked from sending Apple Events directly — start `pydt4-mcp --http 127.0.0.1:8765 --bearer-token "replace-with-a-secret"` from Terminal first):

```json
{
  "mcpServers": {
    "devonthink": {
      "url": "http://127.0.0.1:8765/mcp",
      "headers": {
        "Authorization": "Bearer replace-with-a-secret"
      }
    }
  }
}
```

## The 61 MCP tools

Use `tools/list` for their named arguments, output schemas, and operation hints. Record targets use `uuid` or `uuids`. Database selectors accept a UUID or an unambiguous name.

- **Browse and read** — `dt_list_databases`, `dt_search_records`, `dt_list_records`, `dt_lookup_records`, `dt_get_selection`, `dt_get_record_relations`, `dt_read_records`, `dt_get_pdf_outline`, `dt_read_pdf_pages`, `dt_get_visuals`.
- **Create, metadata, and organize** — `dt_create_record`, `dt_create_group_path`, `dt_import_file`, `dt_import_attachments`, `dt_capture_url`, `dt_update_records`, `dt_set_tags`, `dt_move_records`, `dt_update_content`, `dt_set_custom_metadata`, `dt_set_front_matter`, `dt_set_reminder`, `dt_define_custom_metadata`, `dt_copy_records`, `dt_merge_records`, `dt_trash_records`, `dt_export_records`.
- **Rules, scripts, and templates** — `dt_list_automation`, `dt_run_automation`, `dt_inspect_script`, `dt_run_script`, `dt_import_template`.
- **Sheets, filing, and versions** — `dt_read_sheet`, `dt_edit_sheet`, `dt_classify_record`, `dt_compare_records`, `dt_list_versions`, `dt_manage_version`.
- **Document processing and AI** — `dt_transcribe_record`, `dt_mark_record`, `dt_summarize_highlights`, `dt_ai_summarize`, `dt_ocr`, `dt_convert_record`, `dt_imprint_pdf`, `dt_chat_research`, `dt_list_chat_models`, `dt_run_chat_skill`.
- **Citations** — `dt_search_crossref`, `dt_resolve_citation`, `dt_apply_citation`, `dt_download_pdf_from_doi`. Resolving metadata is read-only. Applying metadata is a separate call that can also rename the record.
- **Reading list, maintenance, and UI** — `dt_list_reading_list`, `dt_add_to_reading_list`, `dt_refresh_record`, `dt_verify_database`, `dt_maintain_database`, `dt_manage_indexed_files`, `dt_open_in_ui`, `dt_list_workspaces`, `dt_manage_workspace`.

## Calling a tool

After initializing a stdio session using MCP 2025-11-25, send this JSON-RPC request on one line to search for up to ten visible records while returning only each record's UUID and name.

```json
{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"dt_search_records","arguments":{"query":"meeting notes","fields":["uuid","name"],"limit":10}}}
```

Every tool declares an `outputSchema`. On success read `result.structuredContent` directly. The first content block carries the same object as JSON text for compatibility, including for large text results. Images from `dt_get_visuals` follow as separate content blocks.

- For characters 30,001–30,200, call `dt_read_records` with `{"uuids":["<UUID>"],"fields":["plain_text"],"text_offset":30000,"max_text_chars":200}`. Offsets count Unicode code points from zero, independently for `plain_text`, `source` and `markdown_source`. With a window set, each item has `text_truncated` and `next_text_offset` (null at the end). A zero limit means no cap. This bounds MCP transfer, not the underlying Apple Event read.
- For a local PDF, call `dt_get_pdf_outline` with `{"uuid":"<UUID>"}` for bookmarks (title, zero-based depth, page and link), then `dt_read_pdf_pages` with `{"uuid":"<UUID>","pages":[42,43]}` for text in request order. Both return `page_count` and `items`. Pages are **one-based**; generated DEVONthink links use zero-based `?page=`. Non-local bookmarks have null page and link. Request 1–100 pages per call. The isolated PDFKit worker has a 15-second timeout and an 8 MiB output budget. Image-only pages have no text; this does not run OCR.

Domain and tool-input validation errors (MCP SEP-1303) return `isError: true` and a JSON text error with `code`, `message`, and `retryable` so agents can self-correct without crashing out at the JSON-RPC layer. A batch can return `isError: false` with individual failures in its receipt. Check `failed` and `halted_on_timeout` before retrying a write. Cancellation stops the server from starting further batch writes once detected. It cannot undo a committed write or interrupt an Apple Event already in flight. Enabled Smart Rule hooks still run for committed writes. Each request runs independently, even with identical arguments. After a cancellation, disconnect, or timeout, check what was written before retrying to avoid duplicates.

## Composing batch writes

Collect UUIDs with `dt_list_records` (`where`) or `dt_search_records` before changing the matching set. Pagination is not a snapshot. Pass `database` when known to scope UUID lookup. Use `dt_update_records` only for property patches, e.g. `{"uuids":["<UUID>"],"changes":{"rating":5,"unread":false}}`. Tags, moves, content edits, custom metadata, front matter and reminders have separate batch calls. The client decides the order and how to handle failures.

Updates acknowledge the input `uuid` without fetching a fresh summary. Create results correlate to the zero-based input `index`. Copies and moves pair the source `uuid` with `destination_uuid`, which can change across databases. A new or destination UUID is null if it cannot be disclosed after Smart Rules. To inspect current fields, call `dt_read_records` explicitly. Patches are not transactions: check `partial` and each failure's `committed_fields` for properties or metadata keys already written.

For example, with an initialized MCP JavaScript client, tag only visible results of successful moves:

```js
async function archive(client, database, destination_group_uuid) {
  async function call(name, args) {
    const result = await client.callTool({ name, arguments: args });
    if (result.isError) throw new Error(result.content[0].text);
    return result.structuredContent;
  }

  const ids = new Set();
  for (let offset = 0; ; offset += 5000) {
    const page = await call("dt_search_records", {
      database, query: "kind:pdf item:unread rating>=4 NOT tags:archived",
      fields: ["uuid"], offset, limit: 5000
    });
    for (const r of page.items) ids.add(r.uuid);
    if (!page.has_more) break;
  }
  if (!ids.size) return { matched: 0 };

  const moved = await call("dt_move_records", {
    database, uuids: [...ids], destination_group_uuid
  });
  const uuids = moved.succeeded.map(r => r.destination_uuid).filter(Boolean);
  if (moved.halted_on_timeout || !uuids.length) return { moved };
  const tagged = await call("dt_set_tags", { uuids, mode: "add", tags: ["archived"] });
  return { moved, tagged };
}
```

## Smart Rules, scripts, and privacy

- Automatic Smart Rule hooks are off by default. Pass `--auto-smart-rules` to dispatch events for supported writes. `--no-smart-rules` overrides environment opt-ins. With hooks enabled, the server skips dispatch when the local rule inventory confirms that no enabled rule listens to writes. The server rechecks visibility after rules run. Native summaries run their own creation rules.
- Use `dt_list_automation` and `dt_inspect_script` to review installed automation before running it. `dt_run_automation` can trigger an event or explicitly run a named rule or batch configuration. Named runs can bypass their configured search predicates and location limits. `dt_run_script` runs installed AppleScripts with the host's permissions. JXA source can be inspected. Scripts and scripted templates can open dialogs or affect data outside the supplied record list. Rule detail strings prefixed with `bplist-base64:` carry a Base64-encoded binary plist.
- On DEVONthink 4 the server checks `exclude_from_chat` on databases, records, and their ancestor and replicated placements. In enforced mode, unscoped chat skills, local-database chat research, mention summaries, and search or workspace UI calls require all open databases and their records and groups to be visible. Exports and database compression enforce visibility even with the operator override. These checks govern record visibility. They do not scrub sensitive text inside a visible record.
- OCR and file imports require trusted local inputs. Visual replies bound the number and size of rendered PDF pages. AI tools depend on DEVONthink's configured providers and may send data to external services. Concordance, raw feed-markup parsing, thumbnail maintenance, and application or database lifecycle commands are outside the MCP surface.

## DEVONthink versions and licensing

The server supports DEVONthink 3 and 4. DEVONthink 3 supports record and sheet reads, search, and core automation, and reports `dt3_unsupported` for the DEVONthink 4 privacy setting. It returns `unsupported_dt3` for DT4-only operations such as sheet edits, attachment import, content-hash lookup, version tools, transcription, chat and citation commands, and opening the search UI. Some reads return nullable fields or capability notes for unavailable properties.

DEVONthink enforces licensed features at runtime. The MCP server calls the scripting features available to your installed edition. For an in-app setup with built-in PII redaction and interactive MCP Apps, see [DEVONthink's built-in MCP server](https://www.devontechnologies.com/apps/devonthink/ai).
