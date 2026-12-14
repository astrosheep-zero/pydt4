# Historical DT3/DT4 core validation and blocked attempts

The published [DT3 3.9.18 core run](dt3/REPORT.md) and [DT4 4.4.2 core run](dt4/REPORT.md) each passed 10 commands (44 DT3 assertions, 46 DT4 assertions) and restored the original database and window state. They are historical core results, not full command matrices or validation of the current SDK.

## Earlier blocked attempts

The `blocked-*.json` files under `dt3/` and `dt4/` retain the unsuccessful preflight events, tracebacks and source hashes, with local identifiers redacted. The runs were serialized, used the native Apple Event bridge and did not sample either app.

| Target | First event | Outcome |
| --- | --- | --- |
| DEVONthink 4.4.2 | `core/cnte`, application databases (`kocl=DTkb`) | `-1712` after 15.007 s |
| DEVONthink 3.9.18 | `core/cnte`, application databases (`kocl=DTkb`) | `-1712` after 14.994 s |

Both files have `complete=false`, no adjudicated command cases and no database UUID. The timeouts preceded database creation or mutation. Independent AppleScript reads also timed out on both versions, so the timeouts were not isolated to the ctypes bridge. A second registered DT4 bundle on a mounted installer was observed, but neither that nor a helper run-loop issue was established as the cause.

## Address diagnostic and corrections

A subsequent serialized check used a 5 s timeout and the same entitled helper for bundle-ID and PID addresses. Both addresses sent identical `core/getd` version and `core/cnte` database-count requests with valid direct specifiers.

| Target/address | Version read | Database count |
| --- | --- | --- |
| DT4 bundle | 4.4.2, 0.0561 s | 0, 0.0058 s |
| DT4 PID | 4.4.2, 0.0136 s | 0, 0.0162 s |
| DT3 bundle | `-1712`, 5.0124 s | 2, 2.1082 s |
| DT3 PID | 3.9.18, 0.0477 s | 2, 0.0008 s |

These results do not prove a persistent bundle-routing defect. No PID fallback or transport rewrite was introduced. `ElementArray.__len__` was corrected to send the actual selection as the direct operand, preserving nested and filtered scope. The earlier malformed root-count request returned `-1701` in a separate check. Offline regression tests pin the descriptor shapes; they do not count as live passes.

The first count-corrected core runs each passed eight cases before an assertion incorrectly assumed that a group viewer had a document database. Owned-window probes verified that the viewer exposes the expected root but can omit document context. Opening a document tab then exposed its content, database and parent window. The corrected assertions distinguish those two cases without adding readiness delays.

## Verification

No blocked or partial run supplies rows to the published core results. The offline checker verifies native events, semantic assertions, restored state, archived source and dictionary hashes, and helper cleanup. Current helper approval was revoked; legacy exit 64 / OSStatus `-10814` with no app artifact is recorded as absence, not a successful reset.

```sh
python3 scripts/check_live_matrix.py docs/compatibility/dt3/results.json
python3 scripts/check_live_matrix.py docs/compatibility/dt4/results.json
```

See the separate historical [DT3 main-suite matrix](../live-validation/REPORT.md) and [DT4 4.4.2 matrix](../live-validation/dt4/REPORT.md) for their own live evidence and exclusions.
