# Historical DEVONthink 4.4.2 live command validation

This is evidence for SDK base revision `02ca533`, not live validation of the current 150-command DT4 profile.

Started **2026-11-29T20:18:24.322576+08:00**, finished **2026-11-29T20:19:14.886324+08:00**.

**144/144 command keys adjudicated exactly once: 105 passed / 4 defect / 35 not_tested.**
116 command cases include real native events. `not_tested` is not a pass; attempted-but-unobservable UI and edition rejections are explicitly excluded from the passed count.

## Environment and isolation

- DEVONthink 4.4.2 (build 4.4.2); `ProductName:		macOS; ProductVersion:		27.2.1; BuildVersion:		26B131`.
- Tested production baseline: `02ca53382db5b27dcb16cbec0988a12dab99ff5b`.
- Disposable database created by `DEVONthink.create_database` and closed after testing. Paths and helper identifiers are redacted in [results.json](results.json).
- Native Apple Events sent by an entitled test helper, without a mocked sender.
- Fixtures used a loopback-only HTTP server and files under the isolated run directory.
- Original open-database set restored: `True`. Before/after counts: 1/1; identity hashes match: `True`.
- UI preflight permissions (no prompts requested): `{"accessibility_trusted": false, "permission_prompt_requested": false, "screen_capture_allowed": false}`.

## Verify this archived evidence offline

```sh
python3 scripts/check_live_matrix.py docs/live-validation/dt4/results.json
```

The checker uses the archived suite, not the current live runner. For a new live run use the current runner (`scripts/test-live.sh --matrix --target dt4`) and publish to a separate output directory. Diagnostic subsets (`--only`) cannot be published as complete matrices.

## What the assertions cover

Fixtures include nested groups; tagged/commented text and HTML; indexed/imported local files and folder synchronization; sheet rows/cells; existing custom-metadata definitions (never a new global definition); rich-text merge/conversion; a valid PDF with a real Highlight annotation and selectable text; wiki mentions; reusable template text; and a loopback RSS/HTML/JSON/binary/PNG server. The PNG has valid generated chunk CRCs. Web cache tests wait for an actual image request and a complete rendered DOM.

Passed cases assert identities, exact payloads, positive AND negative lookups where appropriate, parent membership, filesystem/xattr content, actual summary text, asynchronous thumbnail creation/removal and actual replacement of a distinct orange-PNG sentinel on update, archive CRCs and retained records—not just lack of an exception. `performRuleCmd` deliberately covers only rejection of a uniquely nonexistent named rule with unchanged fixture state; it never executes a user rule whose actions could run shell/network operations. `synchronizeCmd` covers isolated indexed-folder synchronization, never a user database sync location.

The full profile adds disposable windows, independently styled RTF documents, a clean text-layer PDF and an OCR PNG. Formatting commands are sent to owned text specifiers and count as passed only when the intended text or style change is observable.

DT4 also exercises a MIME attachment fixture, DT4 properties, and attempts record-version commands (excluded under `edition` when global `Versioning` is disabled in user defaults, which the harness never mutates).

## Observed defects (not fixed here)

### Website export not handled

`exportWebsiteCmd`. DEVONthink 4.4.2 returns `-1708 errAEEventNotHandled` for export website, matching the `NSAppleScript` reference.

### Nested JSON scalars returned as strings

`downloadJsonCmd`. DEVONthink 4.4.2 serializes nested JSON numbers and booleans as strings such as `'42'` and `'1'` rather than preserving their types.

### Cached rendered resource

`getDataCmd`. DEVONthink 4.4.2 returns a missing value (`EnumValue(msng)` in pydt4) instead of the cached embedded PNG bytes, even though the loopback server received the image request and WebKit rendered the page containing it.

### Destination group ignored by convert image

`convertImageCmd`. DEVONthink 4.4.2 converts the PNG into a 1-page PDF inside the isolated database, but `DTOCRConvertCommand` ignores the explicit `to` (`DTto`) group specifier and places the output in the input record's parent group, whereas `ocr` (`DTOCRCommand`) honors the identical `DTto` group specifier.

Event arguments/specifiers, native results and errors, assertion actual/expected values, and traceback/case names are retained in `results.json`. The imprinter configuration list records its shape, not user configuration names. Reproduction for each defect is the named `test_*` method in `tests/live_commands.py` via the full suite.

## Exclusions and cleanup

Each exclusion is justified separately in the matrix. Modal editors lack noninteractive submit/cancel controls. Other exclusions reflect shared state, external side effects, edition restrictions, or an inability to independently observe the requested behavior.

Progress show/step/hide events are attempted and hidden again in cleanup. If the live dictionary and WindowServer cannot independently expose the owned indicator/value, and the helper lacks Accessibility/Screen Recording permission, their boolean receipts are NOT counted as meaningful UI coverage. No OS permission prompt, screenshot, unidentified modal dismissal, or user-window automation is used to manufacture it.

Helper cleanup: `2026-11-29T20:19:31.550188+08:00`. The current helper approval was revoked (exit 0); the legacy bundle was not registered (exit 64, OSStatus -10814) and no legacy app remained. No helper apps or cleanup errors remained. Identifiers are redacted; the legacy nonzero result is not recorded as a successful reset.

## Verification and follow-up

`scripts/check_live_matrix.py` proves 144 unique dictionary keys, valid statuses, actual target events and semantic assertions for passes, exact failures for defects, specific exclusion evidence, source-hash correspondence, and helper/database hygiene. Offline tests are not counted as live command coverage.

## Per-command matrix

| Command | Status | Reproducible case / assertion or concrete exclusion |
| --- | --- | --- |
| `addDownloadCmd` | not_tested | safety: Adds to the single application download queue, with no destination/database/queue argument and no remove-one-download command. automatic=False still leaves a user-queue entry; a loopback URL does not isolate or make that entry safely removable. Synchronous download/HTML/JSON commands are live-tested instead. |
| `addItemToReadingListCmd` | not_tested | safety: Adds to an application-global reading list; no removal command exists and reading_list is read-only. A unique isolated record/loopback URL is possible but leaves its entry after closing the DB. Editing ReadingList.plist while the app owns it would race in-memory user state and is not a safe restoration path. |
| `addMetadataCmd` | passed | `test_add_metadata`: Global metadata identifiers, titles and types remain unchanged |
| `addReminderCmd` | passed | `test_add_reminder`: Saved reminder has the requested due date |
| `addRowCmd` | passed | `test_add_row`: Append row succeeds |
| `boldCmd` | passed | `test_bold`: bold changes the first word’s bold trait |
| `classifyCmd` | passed | `test_classify`: Tag-matching seeded group is proposed |
| `closeCmd` | passed | `test_close`: Closing the fixture window leaves its database open |
| `compressDatabaseCmd` | passed | `test_compress`: Archive contains database file data |
| `consolidateCmd` | passed | `test_consolidate`: Consolidation preserves content |
| `convertCmd` | passed | `test_convert`: Converted record retains HTML body |
| `convertFeedCmd` | passed | `test_convert_feed`: RSS converted to HTML with real item |
| `convertImageCmd` | defect | `test_convert_image`: AssertionError("Result goes to the exact requested fixture group: actual=['D080B4BA-7077-4083-BDAF-3F06D3303F8C'], expected=['7347A8A4-9A9A-4ECB-87DF-5E2A05AB368F']") |
| `countCmd` | passed | `test_count`: Database count includes the group and both records |
| `createCmd` | passed | `seed_record`: Text fixture body persisted |
| `createDatabaseCmd` | passed | `create_database`: Database bundle exists on disk |
| `createFormattedNoteCmd` | passed | `test_formatted`: Formatted note retains fixture body |
| `createLocationCmd` | passed | `test_create_location`: Created complete parent hierarchy |
| `createMarkdownCmd` | passed | `test_markdown`: Markdown contains converted loopback body |
| `createPDFDocumentCmd` | passed | `test_pdf`: Rendered PDF contains loopback page text |
| `createThumbnailCmd` | passed | `test_create_thumbnail`: Asynchronous thumbnail actually exists |
| `createWebDocumentCmd` | passed | `test_web`: Web resource body matches local PDF |
| `deconsolidateCmd` | passed | `test_deconsolidate`: Externalized file retains content |
| `deleteCmd` | passed | `test_delete`: Deleted fixture removed from live database records |
| `deleteRowCmd` | passed | `test_delete_row`: Delete row succeeds |
| `deleteThumbnailCmd` | passed | `test_delete_thumbnail`: Thumbnail data removed |
| `deleteWorkspaceCmd` | passed | `test_delete_workspace`: Original workspace list restored |
| `displayChatDialogCmd` | not_tested | modal: Displays an interactive chat dialog in a window or tab with no programmatic submit or cancel parameter. An isolated document does not supply user interaction or contain a subsequent AI request. |
| `displayDateEditorCmd` | not_tested | modal: Always opens an interactive date editor and waits for a human-selected date. The dictionary exposes no automatic cancel or noninteractive default-return parameter. |
| `doJavaScriptCmd` | passed | `test_javascript`: Real JavaScript evaluates arithmetic |
| `downloadCmd` | passed | `test_download`: Binary download preserves NUL and non-UTF8 bytes |
| `downloadHtmlCmd` | passed | `test_download_html`: Downloaded response carries the served HTML content type |
| `downloadImageForPromptCmd` | not_tested | safety: Image generation sends a prompt and optional image to a configured external engine and may incur charges. There is no command-level endpoint override for a loopback test. |
| `downloadJsonCmd` | defect | `test_download_json`: AssertionError("JSON download decodes nested data types: actual={'marker': 'ValidationJSON', 'number': '42', 'nested': {'ok': '1'}}, expected={'marker': 'ValidationJSON', 'number': 42, 'nested': {'ok': True}}") |
| `downloadPDFFromDOICmd` | not_tested | safety: Unpaywall, CrossRef or arXiv lookup downloads a real open-access PDF. An isolated destination limits the record write, not the external request; no local override exists. |
| `duplicateCmd` | passed | `test_duplicate`: Duplicate is in destination group |
| `enterNameCmd` | not_tested | modal: Always displays the modal name editor. default_answer only pre-fills editable text; there is no noninteractive submit/cancel argument. Invoking it would require a human response. A local DB or file cannot remove the modal. |
| `enterUserPasswordCmd` | not_tested | modal: Always displays a modal username/password dialog; no credentials or automatic cancel argument exists. Testing would solicit credentials or strand the app in a modal state. A local service cannot supply the dialog response. |
| `existsCmd` | passed | `test_exists`: Standard exists finds the isolated group |
| `existsCommentCmd` | passed | `test_exists_comment`: Missing comment does not exist |
| `existsFileCmd` | passed | `test_exists_file`: Unknown last path component absent |
| `existsLocationCmd` | passed | `test_exists_location`: Missing hierarchy does not exist |
| `existsPathCmd` | passed | `test_exists_path`: Missing path does not exist |
| `existsRecordWithContentHashCmd` | passed | `test_exists_content_hash`: Unrelated hash does not exist |
| `existsUrlCmd` | passed | `test_exists_url`: Unassigned fixture URL absent |
| `exportCmd` | passed | `test_export`: Exported file equals record text |
| `exportTagsCmd` | passed | `test_export_tags`: Finder xattr contains exported tag |
| `exportWebsiteCmd` | defect | `test_export_website`: AppleEventError('Apple Event DTpa/cd54 (-1708): errAEEventNotHandled: the AppleEvent was not handled by any handler') |
| `findTagsCmd` | passed | `test_tags`: Missing tag has no matches |
| `getCellCmd` | passed | `test_get_cell`: Cell reads match the underlying sheet record |
| `getChatCapabilitiesForEngineCmd` | not_tested | safety: Model capabilities may be queried from the selected chat provider. Engine/model arguments do not offer an offline model table or a way to substitute a loopback endpoint. |
| `getChatModelsForEngineCmd` | not_tested | safety: Model discovery may query the selected provider. The dictionary offers no injectable model table or endpoint override to ensure discovery stays offline. |
| `getChatResponseForMessageCmd` | not_tested | safety: A real completion can send supplied records, images or URLs to an external engine and incur charges. Scoping the source to our database does not isolate provider traffic or tool calls. |
| `getDataCmd` | defect | `test_cached_data`: AssertionError('Cached embedded PNG equals real HTTP bytes: actual=EnumValue(code=\'msng\'), expected=b\'\\x89PNG\\r\\n\\x1a\\n\\x00\\x00\\x00\\rIHDR\\x00\\x00\\x00\\x10\\x00\\x00\\x00\\x10\\x08\\x02\\x00\\x00\\x00\\x90\\x91h6\\x00\\x00\\x00\\x17IDATx\\x9cc\\xf8\\xdf\\xc0@\\x12"M\\xf5\\xa8\\x86Q\\rCJ\\x03\\x00\\x9cu\\x7f\\x10\\x19i$\\x97\\x00\\x00\\x00\\x00IEND\\xaeB`\\x82\'') |
| `getDatabaseWithIDCmd` | passed | `test_database_id`: DB ID resolves exact UUID |
| `getDatabaseWithUUIDCmd` | passed | `test_database_uuid`: DB UUID resolves exact path |
| `getFaviconCmd` | passed | `test_favicon`: Favicon URL resolved |
| `getFeedItemsCmd` | passed | `test_get_feed_items`: Feed item retains the exact description marker |
| `getFeedsCmd` | passed | `test_feeds`: RSS description retained |
| `getFramesCmd` | passed | `test_frames`: Frame URL resolved |
| `getImagesCmd` | passed | `test_images`: Embedded image URL resolved |
| `getKeywordsCmd` | passed | `test_keywords`: Keyword extraction includes fixture hashtag |
| `getLinksCmd` | passed | `test_links`: Link extracted and resolved |
| `getMetadataCmd` | passed | `test_get_metadata`: Read existing custom metadata value |
| `getMetadataOfCmd` | passed | `test_get_metadata_of`: Markdown metadata contains the exact front-matter title |
| `getObjectsCmd` | passed | `test_objects`: Object resource URL resolved |
| `getRecordAtLocationCmd` | passed | `test_location_lookup`: Located exact deepest group |
| `getRecordWithIDCmd` | passed | `test_record_id`: Record ID resolves exact UUID |
| `getRecordWithUUIDCmd` | passed | `test_record_uuid`: Record UUID resolves exact ID |
| `getRichTextCmd` | passed | `test_rich_text`: Rich-text conversion retains text |
| `getSheetsAndScriptsCmd` | passed | `test_sheets_scripts`: Stylesheet and script URLs resolved |
| `getTextCmd` | passed | `test_text`: HTML tags stripped, body retained |
| `getTitleCmd` | passed | `test_title`: HTML title extracted exactly |
| `getVersionsCmd` | not_tested | edition: com.devon-technologies.think Versioning is disabled (0) in macOS user defaults. The native save version command returned None, and the suite never mutates global user preferences. |
| `getWordsCmd` | passed | `test_words`: Concordance includes repeated fixture word |
| `hideProgressCmd` | not_tested | ui_permission: hide_progress was sent in cleanup and returned True, but no owned visible indicator could be established first. The dictionary has no visible-state getter and the helper lacks Accessibility/Screen Recording permission. An absence-of-window check would pass even for a no-op, so this is explicitly not claimed as tested hiding behavior. |
| `importAttachmentsCmd` | passed | `test_import_attachments`: Attachment preserves the decoded MIME payload |
| `importCmd` | passed | `test_import`: Import creates internal, not indexed record |
| `importTemplateCmd` | passed | `test_template`: Imported template content preserved |
| `imprintCmd` | passed | `test_imprint`: Imprint preserves the single-page PDF |
| `imprintConfigurationCmd` | passed | `test_imprint_configuration`: Rejected imprint configuration leaves the PDF unchanged |
| `imprinterConfigurationNamesCmd` | passed | `test_imprinter_names`: Installed imprinter configurations are returned as text names or missing |
| `indexCmd` | passed | `test_index`: Indexed file content is real |
| `italicizeCmd` | passed | `test_italicize`: italicize changes the first word’s italic trait |
| `loadWorkspaceCmd` | not_tested | safety: Loads application-wide windows/databases, not an isolated DB. Saving a temporary snapshot cannot restore unsaved editor state, tab history, or concurrent user changes if load closes/rebuilds their windows. Unique save/delete are tested, but there is no load-in-new-session or DB-scoped alternative. |
| `logCmd` | not_tested | safety: Appends to the user Window > Log panel with no delete-one-entry command. A unique record/action scopes the entry but cannot remove it. Clearing or rewriting Console.log would destroy/race user log entries; result True alone also would not prove an observable entry without broad UI access. |
| `lookupCommentCmd` | passed | `test_lookup_comment`: Comment lookup contains seed record |
| `lookupFileCmd` | passed | `test_lookup_file`: Filename lookup contains indexed fixture |
| `lookupPathCmd` | passed | `test_lookup_path`: Path lookup contains indexed fixture |
| `lookupRecordsWithContentHashCmd` | passed | `test_lookup_content_hash`: Unknown content hash returns no records |
| `lookupUrlCmd` | passed | `test_lookup_url`: URL lookup contains fixture record |
| `makeCmd` | passed | `test_make`: Saved RTF contains the inserted marker on disk |
| `markCmd` | passed | `test_mark`: Repeated mark skips the existing highlight |
| `mergeCmd` | passed | `test_merge`: Merged record contains both inputs |
| `moveCmd` | passed | `test_move`: Move leaves exactly target parent |
| `ocrCmd` | passed | `test_ocr`: OCR recognizes the exact marker from the image pixels |
| `openDatabaseCmd` | passed | `test_open_database`: Reopened only the isolated path |
| `openTabCmd` | passed | `test_tab`: New tab belongs to explicitly supplied window |
| `openWindowCmd` | passed | `test_window`: Sheet source includes the seeded column and cell |
| `optimizeDatabaseCmd` | passed | `test_optimize`: Optimized database retains record content |
| `pasteCmd` | not_tested | safety: Only consumes the system general clipboard; to_=isolated DB isolates the output but not the input. A private NSPasteboard cannot be supplied. Saving/restoring all current types would still overwrite a concurrent user copy and expose fixture text to clipboard-history agents; using the existing clipboard would import private user content into committed test evidence. |
| `performBatchConfigurationCmd` | passed | `test_batch_configuration`: Rejected batch leaves fixture unchanged |
| `performChatResearchCmd` | not_tested | safety: AI-assisted research can call a configured provider and use external sources including arXiv, PubMed, the web and Wikipedia. Scoping records or selecting sources does not sandbox the provider. |
| `performChatSkillCmd` | not_tested | safety: Executes an application-global skill whose configured tools can call external services or write data. The event has no dry-run or sandbox option to keep the effects isolated. |
| `performRuleCmd` | passed | `test_rule`: Rejected rule leaves fixture unchanged |
| `plainCmd` | passed | `test_plain`: plain changes the first word’s underline trait |
| `printCmd` | not_tested | safety: Prints a real window or tab to the default printer, or opens a modal print panel. No destination or print-to-file parameter makes printing an isolated fixture safe on the shared machine. |
| `quitCmd` | not_tested | safety: Terminates the shared application, closing user windows and databases. Even saving=no cannot preserve the current session, and there is no isolated-process or session-restoration argument. |
| `reformatCmd` | passed | `test_reformat`: Reformat preserves the marker and document words |
| `refreshRecordCmd` | passed | `test_refresh`: Refresh imports the served RSS item |
| `replicateCmd` | passed | `test_replicate`: Replication added target parent |
| `resolveBookMetadataCmd` | not_tested | safety: Book metadata resolution contacts services such as Google Books, K10plus, DNB or Open Library. Turning off apply and rename does not stop the network request; no endpoint override exists. |
| `resolveDOIMetadataCmd` | not_tested | safety: The command contacts CrossRef, DOI registration agencies or Unpaywall; apply and rename options bound local record mutations only. No loopback resolver can be injected. |
| `restoreRecordWithCmd` | not_tested | edition: com.devon-technologies.think Versioning is disabled (0) in macOS user defaults. The native save version command returned None, and the suite never mutates global user preferences. |
| `saveCmd` | passed | `test_save`: Save flushes the unique editor edit into the stored RTF |
| `saveVersionCmd` | not_tested | edition: com.devon-technologies.think Versioning is disabled (0) in macOS user defaults. The native save version command returned None, and the suite never mutates global user preferences. |
| `saveWorkspaceCmd` | passed | `test_save_workspace`: Saved workspace appears in live list |
| `scrollToVisibleCmd` | not_tested | ui_permission: scroll to visible was sent to TextStorage in the owned RTF document window. The scripting dictionary exposes no scroll offset or visible range, so a native reply cannot prove that the viewport actually moved. |
| `searchCmd` | passed | `test_search`: No unscoped search results |
| `searchCrossRefCmd` | not_tested | safety: Sends a real CrossRef query. Limit and contact-email parameters only tune that request; no injectable client or loopback endpoint keeps the lookup offline. |
| `selectGroupCmd` | not_tested | modal: Always displays a modal destination-group selector. for_=isolated DB scopes choices, but buttons/name/tags only configure controls; none selects/submits a group without a human response. |
| `setCellCmd` | passed | `test_set_cell`: Cell update succeeds |
| `showProgressCmd` | not_tested | ui_permission: show_progress was sent and returned True, but no separately observable owned progress panel appeared in WindowServer or the scriptable window collection. The indicator may be an in-window view; the helper has neither Accessibility nor Screen Recording permission (see evidence), and the dictionary exposes no visible/title/value property. Cannot assert actual indicator presentation without requesting extra human OS permission; no production UI was automated or screens captured. |
| `showSearchCmd` | not_tested | safety: Changes frontmost main-window search state or creates a main window. There is no database scope or scriptable inverse that restores the original query and scope. |
| `similarCmd` | passed | `test_similar`: Similarity results remain scoped |
| `startDownloadsCmd` | not_tested | safety: Starts the whole shared download queue; no item/queue/database argument or queue-state getter exists. There may be pre-existing paused user downloads. Loopback fixtures and restoring a stop flag cannot undo unrelated network requests or imported files already started. |
| `stepProgressCmd` | not_tested | ui_permission: step_progress was sent and returned True with cancelled_progress=False, but the dictionary exposes no step/value/title getter and no owned panel was independently observable after show_progress. Accessibility and Screen Recording are not granted to the helper. Local fixtures cannot expose the indicator step value, and a boolean receipt alone is not counted as meaningful live coverage. |
| `stopDownloadsCmd` | not_tested | safety: Stops the whole shared download queue with no item/queue/database argument. No API exposes which user transfers were active, so their exact running state cannot be restored. The isolated DB cannot own this application-global queue. |
| `strikeCmd` | passed | `test_strike`: strike changes the first word’s strike trait |
| `summarizeContentsCmd` | not_tested | safety: Creates a summary record using the configured AI functionality, which can transmit record contents to a paid or external provider. Neither an offline engine nor a dry-run can be selected via this event. |
| `summarizeHighlightsCmd` | passed | `test_highlights`: Summary contains PDF highlight/annotation text |
| `summarizeMentionsCmd` | passed | `test_mentions`: Summary names real mentioning record |
| `summarizeTextCmd` | not_tested | safety: The configured summarization provider may receive the supplied text or charge for the request. The style option does not select an offline engine, override the endpoint, or suppress execution. |
| `synchronizeCmd` | passed | `test_synchronize`: New file incorporated into indexed group |
| `transcribeCmd` | not_tested | safety: Uses an application-configured transcription engine and has no engine, offline, or endpoint argument. A local fixture cannot bound provider configuration or traffic; OCR is validated separately. |
| `unboldCmd` | passed | `test_unbold`: unbold changes the first word’s bold trait |
| `underlineCmd` | passed | `test_underline`: underline changes the first word’s underline trait |
| `unitalicizeCmd` | passed | `test_unitalicize`: unitalicize changes the first word’s italic trait |
| `unstrikeCmd` | passed | `test_unstrike`: unstrike changes the first word’s strike trait |
| `ununderlineCmd` | passed | `test_ununderline`: ununderline changes the first word’s underline trait |
| `updateCmd` | passed | `test_update`: Markdown source preserves the literal markup |
| `updateThumbnailCmd` | passed | `test_update_thumbnail`: Update actually replaces sentinel with regenerated PDF thumbnail |
| `verifyDataIntegrityCmd` | passed | `test_integrity`: Fresh isolated DB has zero invalid file hashes |
| `verifyDatabaseCmd` | passed | `test_verify`: Verify preserved DB identity |

## Evidence integrity

Suite SHA-256: `4dee4db4610388c65401c8abd7cb73baa3aea88391f7a75bcbb43a1cdd3a0e79`.
Full raw results SHA-256: `5c1e9b57040e68c88b5985f7d71092df6d0d9a4a725d29de4c9a82e2ec8b46dc`.
Full append-only native-event journal SHA-256: `06ae471793092ce5dad3173b05c917067cedef4beaf7b67f27c388283349e0d6`.
Raw database names/paths outside the isolated fixture are redacted in committed metadata; only before/after identity hashes/counts are published. The original raw logs remain ignored beside the generated DB.
