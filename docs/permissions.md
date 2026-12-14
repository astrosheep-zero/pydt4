# macOS Automation permissions

Because `pydt4` and `pydt4-mcp` talk to DEVONthink through macOS Apple Events, macOS requires Automation consent for the app running Python (your terminal, IDE, or desktop MCP client).

## Common errors (`-1743`, `-1744`, `AppleEventPermissionError`)

- **`-1743` (Not authorized to send Apple events)**: macOS denied Automation access for the host app, or the host app cannot request Automation permission at all.
- **`-1744` (User consent required)**: macOS needs an interactive approval prompt, which cannot be answered from a non-interactive background process until granted once.

## How to fix it

1. **Check System Settings**: Open **System Settings → Privacy & Security → Automation**, find your terminal or host app (e.g., Terminal, iTerm2, VS Code, Cursor, Claude), and enable the toggle for **DEVONthink** (and/or **DEVONthink 3**).
2. **Approve DEVONthink 4 and DEVONthink 3 separately**: DEVONthink 4 (`com.devon-technologies.think`) and DEVONthink 3 (`com.devon-technologies.think3`) have different bundle IDs and require separate Automation toggles.
3. **Trigger the macOS permission prompt manually**: Run the matching one-liner from the same terminal or environment you plan to use:

```bash
# Trigger consent prompt for DEVONthink 4
osascript -e 'tell application id "com.devon-technologies.think" to count of databases'

# Trigger consent prompt for DEVONthink 3
osascript -e 'tell application id "com.devon-technologies.think3" to count of databases'
```

4. **Reset consent only as a last resort.** This resets **all** Apple Events permissions for the specified host, not just DEVONthink. The example uses Terminal's bundle ID. Substitute your host app's ID if it differs.

```bash
tccutil reset AppleEvents com.apple.Terminal
```

5. **Hardened-Runtime GUI clients that silently fail with `-1743`**: Some signed macOS desktop apps are built with Hardened Runtime *without* the `com.apple.security.automation.apple-events` entitlement. When those apps spawn a stdio child process like `pydt4-mcp`, macOS can return `-1743` without ever showing a permission dialog. The clean workaround is to run `pydt4-mcp` in **Streamable HTTP** mode from Terminal (which does have the entitlement) and connect your GUI client to `http://127.0.0.1:8765/mcp` with a Bearer token.
