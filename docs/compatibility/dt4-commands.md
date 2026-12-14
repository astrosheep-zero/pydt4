# DT4-only typed command API

The current DEVONthink **4.5** profile exposes **150 typed commands** on
`DEVONthink`: 116 shared with DT3 3.9.18 and 34 DT4-only commands listed below.
All are also available through `call_command`. Module-level `COMMANDS` remains
the 93-command DT3 main-suite baseline. DT3 rejects the 34 DT4-only commands
with `UnsupportedFeatureError` before sending an event.
`tests/test_dt4_vocabulary.py` checks the source-defined typed inventory.

**Typed wrapper availability is not live validation.** The historical
[DT4 4.4.2 matrix](../live-validation/dt4/REPORT.md) adjudicated 144 keys at
`02ca533`, with 105 passes; it predates the six commands added in 4.5. The
historical [DT3 matrix](../live-validation/REPORT.md) adjudicated 93 keys at
`40cbc61`, not the current 116-command DT3 profile.
There is no dynamic method installation or second transport. `get_metadata_of`
is the new HTML/Markdown metadata API; existing `get_metadata` / `getMetadataCmd`
remains custom metadata, unchanged.
The complete canonical map is `pydt4.sdef.DT4_COMMAND_METHODS`.

## Dictionary proof and manifest

Authority: `/Applications/DEVONthink.app/Contents/Resources/DEVONthink.sdef`,
version **4.5**, SHA-256
`2975c82183f8304e90ab0a2ede22126e64eea7025fcfd24eaad732a3e763f1da`.
`docs/compatibility/dictionaries.json` preserves signatures, new-command and
parameter descriptions, all 11 record-type definitions, and enum synonyms. The
DT3 extension sources are recorded separately from the two main DT3 files.
`python3 scripts/check_terminology.py` independently regenerates these definitions
from installed dictionaries without opening applications or sending events.
The wire tests also pin event IDs, parameter codes, presence and requiredness
independently of that generator. Capitalization is significant: `cdA3` is add
reminder, while `cda3` downloads an image.

`[]` denotes a list. The direct column describes the positional `----` operand,
not a named `record` parameter. Result types below are dictionary declarations;
Python conversion is described after the table.

| Typed method | Raw key | Event pair | Direct | Dictionary result |
| --- | --- | --- | --- | --- |
| [`add_front_matter`](../dt4-commands/add_front_matter.md) | `addFrontMatterCmd` | `DTpacdbd` | required | boolean |
| [`add_tags`](../dt4-commands/add_tags.md) | `addTagsCmd` | `DTpacdb8` | required | boolean |
| [`define_custom_metadata`](../dt4-commands/define_custom_metadata.md) | `defineCustomMetadataCmd` | `DTpacdba` | required | custom meta data definition, missing value |
| [`get_front_matter`](../dt4-commands/get_front_matter.md) | `getFrontMatterCmd` | `DTpacdbc` | none | rich text, text, number, integer, real, boolean, date, any[], dictionary, missing value |
| [`remove_tags`](../dt4-commands/remove_tags.md) | `removeTagsCmd` | `DTpacdb9` | required | boolean |
| [`update_front_matter`](../dt4-commands/update_front_matter.md) | `updateFrontMatterCmd` | `DTpacdbb` | none | boolean |
| [`add_reminder`](../dt4-commands/add_reminder.md) | `addReminderCmd` | `DTpacdA3` | required | reminder, missing value |
| [`download_image_for_prompt`](../dt4-commands/download_image_for_prompt.md) | `downloadImageForPromptCmd` | `DTpacda3` | required | raw data, missing value |
| [`display_chat_dialog`](../dt4-commands/display_chat_dialog.md) | `displayChatDialogCmd` | `DTpacdf0` | required | text, missing value |
| [`display_date_editor`](../dt4-commands/display_date_editor.md) | `displayDateEditorCmd` | `DTpacd9f` | optional | date, missing value |
| [`exists_record_with_content_hash`](../dt4-commands/exists_record_with_content_hash.md) | `existsRecordWithContentHashCmd` | `DTpacd9d` | required | boolean |
| [`get_chat_capabilities_for_engine`](../dt4-commands/get_chat_capabilities_for_engine.md) | `getChatCapabilitiesForEngineCmd` | `DTpacdb1` | required | chat model capabilities, missing value |
| [`get_chat_models_for_engine`](../dt4-commands/get_chat_models_for_engine.md) | `getChatModelsForEngineCmd` | `DTpacdb0` | required | text[] |
| [`get_chat_response_for_message`](../dt4-commands/get_chat_response_for_message.md) | `getChatResponseForMessageCmd` | `DTpacda2` | required | text, array, dictionary, raw data, missing value |
| [`get_feed_items`](../dt4-commands/get_feed_items.md) | `getFeedItemsCmd` | `DTpacdA5` | required | feed item[], missing value |
| [`get_metadata_of`](../dt4-commands/get_metadata_of.md) | `getMetadataOfCmd` | `DTpacda4` | optional | dictionary, missing value |
| [`get_versions`](../dt4-commands/get_versions.md) | `getVersionsCmd` | `DTpacda7` | none | record[], missing value |
| [`import_attachments`](../dt4-commands/import_attachments.md) | `importAttachmentsCmd` | `DTpacdA6` | none | record[], missing value |
| [`lookup_records_with_content_hash`](../dt4-commands/lookup_records_with_content_hash.md) | `lookupRecordsWithContentHashCmd` | `DTpacd9e` | required | record[], missing value |
| [`mark`](../dt4-commands/mark.md) | `markCmd` | `DTpamk01` | none | integer |
| [`perform_batch_configuration`](../dt4-commands/perform_batch_configuration.md) | `performBatchConfigurationCmd` | `DTpacdb2` | required | boolean |
| [`perform_chat_research`](../dt4-commands/perform_chat_research.md) | `performChatResearchCmd` | `DTpacdaf` | required | chat research result[], missing value |
| [`perform_chat_skill`](../dt4-commands/perform_chat_skill.md) | `performChatSkillCmd` | `DTpacdb7` | none | text, missing value |
| [`resolve_doi_metadata`](../dt4-commands/resolve_doi_metadata.md) | `resolveDOIMetadataCmd` | `DTpacdb3` | optional | DOI metadata, missing value |
| [`resolve_book_metadata`](../dt4-commands/resolve_book_metadata.md) | `resolveBookMetadataCmd` | `DTpacdb4` | optional | book metadata, missing value |
| [`download_pdf_from_doi`](../dt4-commands/download_pdf_from_doi.md) | `downloadPDFFromDOICmd` | `DTpacdb5` | required | content, missing value |
| [`search_crossref`](../dt4-commands/search_crossref.md) | `searchCrossRefCmd` | `DTpacdb6` | required | DOI metadata[], missing value |
| [`restore_record_with`](../dt4-commands/restore_record_with.md) | `restoreRecordWithCmd` | `DTpacda8` | none | boolean |
| [`save_version`](../dt4-commands/save_version.md) | `saveVersionCmd` | `DTpacda6` | none | record, missing value |
| [`show_search`](../dt4-commands/show_search.md) | `showSearchCmd` | `DTpacdaa` | optional | boolean |
| [`summarize_contents`](../dt4-commands/summarize_contents.md) | `summarizeContentsCmd` | `DTpacdA4` | none | content, missing value |
| [`summarize_text`](../dt4-commands/summarize_text.md) | `summarizeTextCmd` | `DTpacdB0` | required | text, missing value |
| [`transcribe`](../dt4-commands/transcribe.md) | `transcribeCmd` | `DTpacda5` | none | text, missing value |
| [`update`](../dt4-commands/update.md) | `updateCmd` | `DTpacda9` | none | boolean |

## Raw arguments and enums

`call_command` accepts the raw key with or without `Cmd`. Pass direct operands
positionally, named operands using the dictionary **Cocoa key** converted by
`pydt4.models.snake`, with a trailing underscore for Python keywords. For example,
`baseURL` becomes `base_url`, `as` becomes `as_`, `maxResults` becomes `max_results`.
Some keys differ from human dictionary labels: chat dialog name is `title`,
chat response's "as" is `filetype`, "tool calls" is `toolcalls`, mark's terms
are `strings` and comments are `comments`, update's "with text" is `text`, and
book metadata's API key is `key`. No arguments are silently discarded.

Raw values must already be encoded: paths as POSIX strings, enums as `EnumValue`
from `app.terminology.resolve_enum(domain, value)`, objects/specifiers and raw
reminder property dictionaries in the dictionary's shape. The dispatcher checks
direct presence, object-specifier shape, supported argument names and mandatory
named operands, not exhaustive Python runtime types or application-level content.
`False`, `0`, empty strings, dictionaries and lists count as supplied; `None`
omits an operand. For add reminder, the dictionary additionally requires reminder
properties `schedule` and `due date`; the application validates these contents.

Display chat dialog requires a **tab or window** object/specifier directly; it
is not limited to sheet records. Its `prompt` operand is required even though
its value may explicitly be missing. Raw callers pass `EnumValue('msng')` or
`typecode('msng')` to encode that value; `prompt=None` omits it and fails before
sending. See the [typed method page](../dt4-commands/display_chat_dialog.md)
for its explicit-missing prompt handling.

The new profile-only enum domains are:

| Domain | FourCC | Enumerators (including dictionary synonyms) |
| --- | --- | --- |
| `ChatEngine` | `ChEg` | Apple Intelligence, ChatGPT, Claude, Gemini, Mistral / Mistral AI, Perplexity, OpenRouter, OpenAI Compatible / GPT4All, LM Studio, Ollama, Remote Ollama |
| `ImageEngine` | `ImEg` | FluxKlein / FluxSchnell, FluxPro, FluxMax / FluxProUltra, GPTImage / GPTImage1, NanoBananaLite, NanoBanana, NanoBananaPro, Recraft / Recraft3, Ollama, Remote Ollama |
| `ChatUsage` | `ChUg` | cheapest, auto, best |
| `SummaryStyle` | `Ssty` | list summary, key points summary, table summary, text summary, custom summary |
| `UpdateMode` | `Umod` | replacing, appending, inserting |

Names, normalized spellings and FourCCs resolve through the instance profile.
DT3 raises `UnsupportedFeatureError` for absent domains before dispatch;
an invalid value in a supported domain raises `ValueError`.
The dictionary misspells the SummaryStyle domain synonym tag as `synonam`;
`SummaryStyle` is explicitly named by this SDK rather than inferred from that tag.
Shared enum templates and other clients/extensions are not mutated.

## Result decoding and scope

Existing recursive descriptor decoding remains authoritative: dictionaries and
lists stay structured, FourCC record fields stay FourCC keys, dates are timezone-
aware `datetime` values, and returned SDK objects retain the originating bridge.
The five result record types (chat model capabilities, chat research result,
DOI metadata, book metadata, feed item) are recorded in the normalized evidence.
For commands declaring those result types, native `CHmc`, `CHrr`, `DTdo`, `DTbm`
and `DNfi` descriptors are locally coerced to `reco` and decoded with the existing
bridge, recursively through result lists/dictionaries. The same schema-driven
rule handles authentication results (`ATHr`) and group selector results (`GSLr`),
and the `last_downloaded_response` (`HTrs`) and `reading_list` (`RDLp`) properties.
Unrelated typed/unknown descriptors remain opaque. QuickDraw rectangles unpack
as `[left, top, right, bottom]` and native RGB colors as `[red, green, blue]`.

Commands or properties that declare `missing value` normalize `enum` / `type`
`msng` to `None`. Existing null/missing descriptors still decode as before. Only the two new raw-data result contracts (download image and chat
response) additionally decode a top-level `****` descriptor to `bytes`, including
empty bytes. Unknown nonbinary descriptor types are retained. This is not a
change to global `unpack`, nested opaque data, or raw `call_command('downloadCmd', ...)`
decoding (`DEVONthink.download()` decodes its own `****` binary reply directly).
Raw calls and typed wrappers otherwise share `_command`.

Offline descriptor tests use injected senders and do not establish live app or
provider behavior. The published core runs also remain historical: the checker
binds their recorded source hashes to the archived snapshots
`core-source-2715e36.json.gz` and `core-source-02ca533.json.gz`. Fresh evidence
must match current sources.

## Shared Standard, Extended Text, OCR, and Imprint commands

The 23 shared extension methods are listed in `pydt4.sdef.EXTENSION_COMMAND_METHODS`:

- **Standard**: `close`, `save`, `print_document` (also `print_`), `quit`, `count`,
  `exists`, and `make`. `count(..., each='record')` and `make('record', ...)` also
  accept class FourCCs. `make` resolves record property names and enums, and
  `print_document` encodes `with_properties` as a `pset` record. File targets
  for `print_document`, `close`'s `saving_in`, and `save`'s `in_` and `as_`
  are DT3-only. On DT4, pass a window or tab specifier to `print_document`.
- **Extended Text**: `bold`, `italicize`, `plain`, `reformat`, `scroll_to_visible`,
  `strike`, `unbold`, `underline`, `unitalicize`, `unstrike`, and `ununderline`.
  Each is also available directly on `TextStorage`.
- **OCR**: `convert_image` and `ocr`. The profile selects the correct wire
  parameter for `type`; `ocr(attributes=...)` uses an Apple Event record on DT3
  and a typed `PDFp` record on DT4.
- **Imprint**: `imprinter_configuration_names`, `imprint_configuration`, and
  `imprint`. The profile selects the version-specific parameter codes.

Both profiles support the shared enum domains `SaveOptions`,
`PrintingErrorHandling`, `TextAlignment`, `OCRConvertType`, `BorderStyleType`,
`ImprintPosition`, and `OccurrenceType`. They accept dictionary labels, aliases,
and FourCCs; for example, `center` and `centered` both select the same imprint
position.

`TextStorage` exposes text content, formatting properties, and `attachments`,
`attribute_runs`, `characters`, `paragraphs`, and `words` collections. Attachments
are represented by `AttachmentTextStorage`. Use `text.words.range(1, 3)` for
one lazy specifier covering the first three words (one-based, inclusive), or
`text.words[0:3]` for a Python slice of separate elements.

DT4-only properties fail locally on DT3, including when used in a collection
projection or `whose` filter. For example, `Record.markdown_source`,
`Database.versioning`, and `TextStorage.multiple_line_height` are DT4-only.
`Record.geolocation` is readable on both versions but writable only on DT4.
