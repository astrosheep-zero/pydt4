# Follow-up from the historical DT3 matrix

These four issue families cover the seven defects observed on DEVONthink 3.9.18 at SDK revision `40cbc61`. They are not findings about the current release.

- **`downloadCmd`**: The wrapper returned an `AEDescriptor` for a binary reply, not the annotated `bytes`.
- **`addRowCmd`, `getCellCmd`, `setCellCmd`, `deleteRowCmd`**: Current-sheet commands returned null without reading or changing the isolated sheet. The same-helper AppleScript read also returned null.
- **`createMarkdownCmd`**: Converting loopback HTML produced an “Invalid URL provided” body.
- **`getDataCmd`**: A loaded DOM/cache resource returned a missing value instead of the served image bytes.

The two custom-metadata -4 errors reflect unmet edition requirements, and progress UI could not be verified without observable UI state. See [the historical report](REPORT.md) for command-specific exclusions.
