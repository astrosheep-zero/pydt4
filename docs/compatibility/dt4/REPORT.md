# Historical DEVONthink 4.4.2 core validation

Target: `dt4` / `com.devon-technologies.think`; application 4.4.2, dictionary 4.4.2.
Recorded: 2026-11-29T20:18:19.456902+08:00 → 2026-11-29T20:18:23.338824+08:00.

10 core commands passed with 46 semantic assertions. This is version-specific evidence, not the full command matrix or validation of the current SDK.

Transport: native Apple Events sent by an entitled test helper.
Isolated database identity and restored database/window state are recorded in [results.json](results.json).
No production database was opened or migrated. No AI, modal, edition-gated commands or sampling was part of this core suite.

## Verify this archived evidence offline

```sh
python3 scripts/check_live_matrix.py docs/compatibility/dt4/results.json
```

For a separate live core test, use the current runner (`scripts/test-live.sh --core --target dt4`). Do not publish a new run over this archive.

## Core behavior

| Command | Status | Reproducible case / assertion |
| --- | --- | --- |
| `createCmd` | passed | `seed_record`: Text fixture body persisted |
| `createDatabaseCmd` | passed | `create_database`: Database bundle exists on disk |
| `exportCmd` | passed | `test_core_export`: Exported file matches updated body exactly |
| `getRecordWithUUIDCmd` | passed | `test_properties_and_update`: Version-specific smart-group collection finds created group |
| `importCmd` | passed | `test_core_import`: Import returns a text record without removed type argument |
| `indexCmd` | passed | `test_core_index`: Indexed record reports indexed flag |
| `openDatabaseCmd` | passed | `test_open_database`: Reopened only the isolated path |
| `openTabCmd` | passed | `test_core_tab`: Parent window now exposes the isolated document database |
| `openWindowCmd` | passed | `test_core_windows`: Forced window root references exactly the isolated group/database |
| `searchCmd` | passed | `test_scoped_search`: Database search scope resolves to its own root |

## Provenance

Native events, actual/expected assertions, dictionary hashes and exact Python source hashes are retained in `results.json`, with local paths and helper identifiers redacted. The digests below identify the original raw files.
Raw result SHA-256: `b9e4ca43f52c0f2e33933a5932823762c74282adbda727e4f4c7df8d0925babd`.
Journal SHA-256: `04e92a331fe4e2ca9127ddb1eaeb544b6ddc5113ce914eb9d5cd87cb1db078df`.
Final helper cleanup: `2026-11-29T20:19:31.550188+08:00`. Legacy -10814 absence is retained with the helper identity redacted, not rewritten as success.

This core run does not re-adjudicate the historical DT3 defects or test the DT4-only wrappers.
