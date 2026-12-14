# Historical DEVONthink 3.9.18 live command validation

This is evidence for SDK base revision `40cbc61`, not live validation of the current 116-command DT3 profile.

Started **2026-10-31T19:08:30.361014+08:00**, finished **2026-10-31T19:08:50.259285+08:00**.

**93/93 command keys adjudicated exactly once: 71 passed / 7 defect / 15 not_tested.**
83 command cases include real native events. `not_tested` is not a pass; attempted-but-unobservable UI and edition rejections are explicitly excluded from the passed count.

## Environment and isolation

- DEVONthink 3.9.18 (build 3.9.18); `ProductName:		macOS; ProductVersion:		27.2; BuildVersion:		26B123`.
- Tested production baseline: `40cbc61a71f97dedda349dd24c8af9cf0683e0ab`.
- Disposable database created by `DEVONthink.create_database` and closed after testing. Paths and helper identifiers are redacted in [results.json](results.json).
- Native Apple Events sent by an entitled test helper, without a mocked sender.
- Fixtures used a loopback-only HTTP server and files under the isolated run directory.
- Original open-database set restored: `True`. Before/after counts: 2/2; identity hashes match: `True`.
- UI preflight permissions (no prompts requested): `{"accessibility_trusted": false, "permission_prompt_requested": false, "screen_capture_allowed": false}`.

## Verify this archived evidence offline

```sh
python3 scripts/check_live_matrix.py
```

The checker uses the archived suite, not the current live runner. For a new live run use the current runner (`scripts/test-live.sh --matrix --target dt3`) and publish to a separate output directory. Diagnostic subsets (`--only`) cannot be published as complete matrices.

## What the assertions cover

Fixtures include nested groups; tagged/commented text and HTML; indexed/imported local files and folder synchronization; sheet rows/cells; existing custom-metadata definitions (never a new global definition); rich-text merge/conversion; a valid PDF with a real Highlight annotation and selectable text; wiki mentions; reusable template text; and a loopback RSS/HTML/JSON/binary/PNG server. The PNG has valid generated chunk CRCs. Web cache tests wait for an actual image request and a complete rendered DOM.

Passed cases assert identities, exact payloads, positive AND negative lookups where appropriate, parent membership, filesystem/xattr content, actual summary text, asynchronous thumbnail creation/removal and actual replacement of a distinct orange-PNG sentinel on update, archive CRCs and retained records—not just lack of an exception. `performRuleCmd` deliberately covers only rejection of a uniquely nonexistent named rule with unchanged fixture state; it never executes a user rule whose actions could run shell/network operations. `synchronizeCmd` covers isolated indexed-folder synchronization, never a user database sync location.

## Observed defects (not fixed here)

### Binary return decoding

`downloadCmd`. The native reply has descriptor type `****` and the exact expected binary payload hash, but `download()` returns `AEDescriptor`, not its annotated `bytes`. This is a wrapper decoding/type-contract defect, not a failed HTTP transfer.

### Current-sheet command no-ops

`addRowCmd`, `getCellCmd`, `setCellCmd`, `deleteRowCmd`. The isolated sheet is current, has type `tabl`, and both viewer/document report its 1x2 shape. Commands return null and reads/writes do not meet the requested state. A read-only `NSAppleScript` reference under the same helper also returned null for `get cell at column 1 row 1`; this is observed installed-application behavior, not proof of an incorrect pydt4 event code. The suite tries both a dedicated document window and a dedicated viewer without touching the user viewer.

### Loopback Markdown conversion

`createMarkdownCmd`. The application creates a Markdown record with the correct title/type but stores `<h4>Invalid URL provided</h4>` instead of the served HTML body. Downloading the same loopback HTML succeeds. This is an installed-application/local-URL conversion mismatch; no public-network dependency was introduced to hide it.

### Cached rendered resource

`getDataCmd`. The loopback server receives the real embedded PNG request and the tab has a complete DOM containing one image, but `get_data` returns a missing-value enum instead of those bytes. Both explicit tab targeting and cacheable response headers are supplied. The report does not attribute this solely to pydt4: the application supplied a missing result; pydt4 additionally exposes that result as `EnumValue(msng)`.

`results.json` retains event arguments, native results or errors, assertion values and tracebacks, with local identifiers redacted. Each defect records the case name in the archived suite.

## Exclusions and cleanup

Each exclusion is justified separately in the matrix. Three modal editors lack noninteractive submit/cancel controls. Shared download queue controls cannot be scoped/restored; reading-list/log additions lack safe remove-one-entry APIs; clipboard replacement would race user copying/history; loading a workspace cannot safely reconstruct unsaved/concurrent user editor state. Temporary workspace SAVE/DELETE are tested and restored. The installed edition explicitly rejects custom-metadata scripting with error -4, rather than a missing fixture being called coverage.

Progress show/step/hide events are attempted and hidden again in cleanup. If the live dictionary and WindowServer cannot independently expose the owned indicator/value, and the helper lacks Accessibility/Screen Recording permission, their boolean receipts are NOT counted as meaningful UI coverage. No OS permission prompt, screenshot, unidentified modal dismissal, or user-window automation is used to manufacture it.

Helper cleanup: `2026-10-31T19:08:50.458765+08:00`. The current helper approval was revoked (exit 0); the legacy bundle was not registered (exit 64, OSStatus -10814) and no legacy app remained. No helper apps or cleanup errors remained. Identifiers are redacted; the legacy nonzero result is not recorded as a successful reset.

## Verification and follow-up

The original 114 deterministic API tests pass. Twelve additional offline evidence-integrity tests also pass (126 total); they enforce the report/matrix contract and are not counted as live command coverage. `scripts/check_live_matrix.py` proves 93 unique dictionary keys, valid statuses, actual target events and semantic assertions for passes, exact failures for defects, specific exclusion evidence, source-hash correspondence, and helper/database hygiene.

See [FOLLOW_UP.md](FOLLOW_UP.md) for the four issue families behind the seven observed defects.

An earlier diagnostic attempt encountered an unidentified DEVONthink modal: property reads worked but creation returned missing immediately. `modal-interruption.json` preserves that separate incomplete attempt and the read-only sample showing `QLPreviewPanelController` → `NSAlert.runModal` in all 814 main-thread samples. The test harness did not dismiss the modal or restart DEVONthink. After the modal was no longer present, this complete run passed its modal preflight. The interrupted attempt supplies no rows or passes to this matrix.

## Per-command matrix

| Command | Status | Reproducible case / assertion or concrete exclusion |
| --- | --- | --- |
| `addDownloadCmd` | not_tested | safety: Adds to the single application download queue, with no destination/database/queue argument and no remove-one-download command. automatic=False still leaves a user-queue entry; a loopback URL does not isolate or make that entry safely removable. Synchronous download/HTML/JSON commands are live-tested instead. |
| `addItemToReadingListCmd` | not_tested | safety: Adds to an application-global reading list; no removal command exists and reading_list is read-only. A unique isolated record/loopback URL is possible but leaves its entry after closing the DB. Editing ReadingList.plist while the app owns it would race in-memory user state and is not a safe restoration path. |
| `addMetadataCmd` | not_tested | edition: Success behavior requires an unavailable DEVONthink edition/license: the real event returned -4, "AppleScript command not supported by this edition." This run does not upgrade licensing or alter registration. The isolated record and existing key were supplied; isolation cannot grant the missing feature. |
| `addRowCmd` | defect | `test_add_row`: AssertionError("Append changes exact sheet cells: actual=[['Orange', '1']], expected=[['Orange', '1'], ['Banana', '2']]") |
| `classifyCmd` | passed | `test_classify`: Tag-matching seeded group is proposed |
| `compressDatabaseCmd` | passed | `test_compress`: Archive contains database file data |
| `consolidateCmd` | passed | `test_consolidate`: Consolidation preserves content |
| `convertCmd` | passed | `test_convert`: Converted record retains HTML body |
| `convertFeedCmd` | passed | `test_convert_feed`: RSS converted to HTML with real item |
| `createCmd` | passed | `seed_record`: Text fixture body persisted |
| `createDatabaseCmd` | passed | `create_database`: Database bundle exists on disk |
| `createFormattedNoteCmd` | passed | `test_formatted`: Formatted note retains fixture body |
| `createLocationCmd` | passed | `test_create_location`: Created complete parent hierarchy |
| `createMarkdownCmd` | defect | `test_markdown`: AssertionError("Markdown contains converted loopback body: actual='title: Validation Orange Title\\n\\n<h4>Invalid URL provided</h4>', expected=None") |
| `createPDFDocumentCmd` | passed | `test_pdf`: Rendered PDF contains loopback page text |
| `createThumbnailCmd` | passed | `test_create_thumbnail`: Asynchronous thumbnail actually exists |
| `createWebDocumentCmd` | passed | `test_web`: Web resource body matches local PDF |
| `deconsolidateCmd` | passed | `test_deconsolidate`: Externalized file retains content |
| `deleteCmd` | passed | `test_delete`: Deleted fixture removed from live database records |
| `deleteRowCmd` | defect | `test_delete_row`: AssertionError("Only selected row removed: actual=[['Orange', '7'], ['DeleteMe', '9']], expected=[['Orange', '7']]") |
| `deleteThumbnailCmd` | passed | `test_delete_thumbnail`: Thumbnail data removed |
| `deleteWorkspaceCmd` | passed | `test_delete_workspace`: Original workspace list restored |
| `doJavaScriptCmd` | passed | `test_javascript`: Real JavaScript evaluates arithmetic |
| `downloadCmd` | defect | `test_download`: AssertionError("Binary download preserves NUL and non-UTF8 bytes: actual=<pydt4.aevent.AEDescriptor object at 0x108a84550>, expected=b'ValidationBinary\\x00\\xff'") |
| `downloadHtmlCmd` | passed | `test_download_html`: Markup download equals served HTML exactly |
| `downloadJsonCmd` | passed | `test_download_json`: JSON download decodes nested data types |
| `duplicateCmd` | passed | `test_duplicate`: Duplicate is in destination group |
| `enterNameCmd` | not_tested | modal: Always displays the modal name editor. default_answer only pre-fills editable text; there is no noninteractive submit/cancel argument. Invoking it would require a human response. A local DB or file cannot remove the modal. |
| `enterUserPasswordCmd` | not_tested | modal: Always displays a modal username/password dialog; no credentials or automatic cancel argument exists. Testing would solicit credentials or strand the app in a modal state. A local service cannot supply the dialog response. |
| `existsCommentCmd` | passed | `test_exists_comment`: Missing comment does not exist |
| `existsFileCmd` | passed | `test_exists_file`: Unknown last path component absent |
| `existsLocationCmd` | passed | `test_exists_location`: Missing hierarchy does not exist |
| `existsPathCmd` | passed | `test_exists_path`: Missing path does not exist |
| `existsUrlCmd` | passed | `test_exists_url`: Unassigned fixture URL absent |
| `exportCmd` | passed | `test_export`: Exported file equals record text |
| `exportTagsCmd` | passed | `test_export_tags`: Finder xattr contains exported tag |
| `exportWebsiteCmd` | passed | `test_export_website`: Exported website retains fixture body |
| `findTagsCmd` | passed | `test_tags`: Missing tag has no matches |
| `getCellCmd` | defect | `test_get_cell`: AssertionError("Cell read returns seeded string: actual=None, expected='Orange'") |
| `getDataCmd` | defect | `test_cached_data`: AssertionError('Cached embedded PNG equals real HTTP bytes: actual=EnumValue(code=\'msng\'), expected=b\'\\x89PNG\\r\\n\\x1a\\n\\x00\\x00\\x00\\rIHDR\\x00\\x00\\x00\\x10\\x00\\x00\\x00\\x10\\x08\\x02\\x00\\x00\\x00\\x90\\x91h6\\x00\\x00\\x00\\x17IDATx\\x9cc\\xf8\\xdf\\xc0@\\x12"M\\xf5\\xa8\\x86Q\\rCJ\\x03\\x00\\x9cu\\x7f\\x10\\x19i$\\x97\\x00\\x00\\x00\\x00IEND\\xaeB`\\x82\'') |
| `getDatabaseWithIDCmd` | passed | `test_database_id`: DB ID resolves exact UUID |
| `getDatabaseWithUUIDCmd` | passed | `test_database_uuid`: DB UUID resolves exact path |
| `getFaviconCmd` | passed | `test_favicon`: Favicon URL resolved |
| `getFeedsCmd` | passed | `test_feeds`: RSS description retained |
| `getFramesCmd` | passed | `test_frames`: Frame URL resolved |
| `getImagesCmd` | passed | `test_images`: Embedded image URL resolved |
| `getKeywordsCmd` | passed | `test_keywords`: Keyword extraction includes fixture hashtag |
| `getLinksCmd` | passed | `test_links`: Link extracted and resolved |
| `getMetadataCmd` | not_tested | edition: Success behavior requires an unavailable DEVONthink edition/license: the real event returned -4, "AppleScript command not supported by this edition." This run does not upgrade licensing or alter registration. The isolated record and existing key were supplied; isolation cannot grant the missing feature. |
| `getObjectsCmd` | passed | `test_objects`: Object resource URL resolved |
| `getRecordAtLocationCmd` | passed | `test_location_lookup`: Located exact deepest group |
| `getRecordWithIDCmd` | passed | `test_record_id`: Record ID resolves exact UUID |
| `getRecordWithUUIDCmd` | passed | `test_record_uuid`: Record UUID resolves exact ID |
| `getRichTextCmd` | passed | `test_rich_text`: Rich-text conversion retains text |
| `getSheetsAndScriptsCmd` | passed | `test_sheets_scripts`: Stylesheet and script URLs resolved |
| `getTextCmd` | passed | `test_text`: HTML tags stripped, body retained |
| `getTitleCmd` | passed | `test_title`: HTML title extracted exactly |
| `getWordsCmd` | passed | `test_words`: Concordance includes repeated fixture word |
| `hideProgressCmd` | not_tested | ui_permission: hide_progress was sent in cleanup and returned True, but no owned visible indicator could be established first. The dictionary has no visible-state getter and the helper lacks Accessibility/Screen Recording permission. An absence-of-window check would pass even for a no-op, so this is explicitly not claimed as tested hiding behavior. |
| `importCmd` | passed | `test_import`: Import creates internal, not indexed record |
| `importTemplateCmd` | passed | `test_template`: Imported template content preserved |
| `indexCmd` | passed | `test_index`: Indexed file content is real |
| `loadWorkspaceCmd` | not_tested | safety: Loads application-wide windows/databases, not an isolated DB. Saving a temporary snapshot cannot restore unsaved editor state, tab history, or concurrent user changes if load closes/rebuilds their windows. Unique save/delete are tested, but there is no load-in-new-session or DB-scoped alternative. |
| `logCmd` | not_tested | safety: Appends to the user Window > Log panel with no delete-one-entry command. A unique record/action scopes the entry but cannot remove it. Clearing or rewriting Console.log would destroy/race user log entries; result True alone also would not prove an observable entry without broad UI access. |
| `lookupCommentCmd` | passed | `test_lookup_comment`: Comment lookup contains seed record |
| `lookupFileCmd` | passed | `test_lookup_file`: Filename lookup contains indexed fixture |
| `lookupPathCmd` | passed | `test_lookup_path`: Path lookup contains indexed fixture |
| `lookupUrlCmd` | passed | `test_lookup_url`: URL lookup contains fixture record |
| `mergeCmd` | passed | `test_merge`: Merged record contains both inputs |
| `moveCmd` | passed | `test_move`: Move leaves exactly target parent |
| `openDatabaseCmd` | passed | `test_open_database`: Reopened only the isolated path |
| `openTabCmd` | passed | `test_tab`: New tab belongs to explicitly supplied window |
| `openWindowCmd` | passed | `test_window`: Sheet window belongs to isolated DB |
| `optimizeDatabaseCmd` | passed | `test_optimize`: Optimized database retains record content |
| `pasteCmd` | not_tested | safety: Only consumes the system general clipboard; to_=isolated DB isolates the output but not the input. A private NSPasteboard cannot be supplied. Saving/restoring all current types would still overwrite a concurrent user copy and expose fixture text to clipboard-history agents; using the existing clipboard would import private user content into committed test evidence. |
| `performRuleCmd` | passed | `test_rule`: Rejected rule leaves fixture unchanged |
| `refreshRecordCmd` | passed | `test_refresh`: Refresh imports the served RSS item |
| `replicateCmd` | passed | `test_replicate`: Replication added target parent |
| `saveWorkspaceCmd` | passed | `test_save_workspace`: Saved workspace appears in live list |
| `searchCmd` | passed | `test_search`: No unscoped search results |
| `selectGroupCmd` | not_tested | modal: Always displays a modal destination-group selector. for_=isolated DB scopes choices, but buttons/name/tags only configure controls; none selects/submits a group without a human response. |
| `setCellCmd` | defect | `test_set_cell`: AssertionError("Underlying sheet contains changed cell: actual='1', expected='7'") |
| `showProgressCmd` | not_tested | ui_permission: show_progress was sent and returned True, but no separately observable owned progress panel appeared in WindowServer or the scriptable window collection. The indicator may be an in-window view; the helper has neither Accessibility nor Screen Recording permission (see evidence), and the dictionary exposes no visible/title/value property. Cannot assert actual indicator presentation without requesting extra human OS permission; no production UI was automated or screens captured. |
| `similarCmd` | passed | `test_similar`: Similarity results remain scoped |
| `startDownloadsCmd` | not_tested | safety: Starts the whole shared download queue; no item/queue/database argument or queue-state getter exists. There may be pre-existing paused user downloads. Loopback fixtures and restoring a stop flag cannot undo unrelated network requests or imported files already started. |
| `stepProgressCmd` | not_tested | ui_permission: step_progress was sent and returned True with cancelled_progress=False, but the dictionary exposes no step/value/title getter and no owned panel was independently observable after show_progress. Accessibility and Screen Recording are not granted to the helper. Local fixtures cannot expose the indicator step value, and a boolean receipt alone is not counted as meaningful live coverage. |
| `stopDownloadsCmd` | not_tested | safety: Stops the whole shared download queue with no item/queue/database argument. No API exposes which user transfers were active, so their exact running state cannot be restored. The isolated DB cannot own this application-global queue. |
| `summarizeHighlightsCmd` | passed | `test_highlights`: Summary contains PDF highlight/annotation text |
| `summarizeMentionsCmd` | passed | `test_mentions`: Summary names real mentioning record |
| `synchronizeCmd` | passed | `test_synchronize`: New file incorporated into indexed group |
| `updateThumbnailCmd` | passed | `test_update_thumbnail`: Update actually replaces sentinel with regenerated PDF thumbnail |
| `verifyDataIntegrityCmd` | passed | `test_integrity`: Fresh isolated DB has zero invalid file hashes |
| `verifyDatabaseCmd` | passed | `test_verify`: Verify preserved DB identity |

## Evidence integrity

Suite SHA-256: `0c7ad662eb0871f6af27f5337e241ca7653a89f6bf7a23b22b73d4177280514a`.
Full raw results SHA-256: `38b1615c74e4a7c97c5214faf8af282f32d93e5ab22cb84e6478ba1bc18f3ed1`.
Full append-only native-event journal SHA-256: `8b940ec50413a756c16aaec070b887b665d11361d334831a541c3765f1cb65bf`.
Raw database names/paths outside the isolated fixture are redacted in committed metadata; only before/after identity hashes/counts are published. The original raw logs remain ignored beside the generated DB.
