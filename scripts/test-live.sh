#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
# Own the cross-target slot before building, cleaning, unlinking logs or opening.
if [ "${1:-}" != --locked-launcher ]; then
    exec python3 "$ROOT/tests/live_support.py" --launch "$ROOT/scripts/test-live.sh" "$@"
fi
LAUNCH_FD=${2:?Missing inherited launcher lock descriptor}
shift 2
python3 "$ROOT/tests/live_support.py" --check-launch-fd "$LAUNCH_FD"
APP="$ROOT/build/Pydt4LiveTests.app"
EXE="$APP/Contents/MacOS/Pydt4LiveTests"
BUNDLE_ID=ai.pydt4.live-tests
if [ "${1:-}" = "--cleanup" ]; then
    exec python3 "$ROOT/scripts/cleanup_live_helpers.py"
fi
MODE=--smoke
case "${1:-}" in
    --matrix|--probe|--core|--smoke) MODE=$1; shift ;;
esac
case " $* " in
    *" --target dt3 "*|*" --target dt4 "*) ;;
    *) echo 'Usage: scripts/test-live.sh [--core|--matrix|--probe|--smoke] --target dt3|dt4' >&2; exit 64 ;;
esac
# Keep the helper and its Automation approval across development runs.
# Revoke permissions and remove artifacts explicitly at final delivery: --cleanup.
if [ ! -x "$EXE" ] || [ "$ROOT/scripts/live_runner.c" -nt "$EXE" ]; then
    mkdir -p "$APP/Contents/MacOS"
    cat > "$APP/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>$BUNDLE_ID</string>
<key>CFBundleName</key><string>Pydt4LiveTests</string>
<key>CFBundleExecutable</key><string>Pydt4LiveTests</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>NSAppleEventsUsageDescription</key><string>Run pydt4 integration tests against DEVONthink.</string>
</dict></plist>
EOF
    cat > "$ROOT/build/live-test-entitlements.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict><key>com.apple.security.automation.apple-events</key><true/></dict></plist>
EOF
    clang "$ROOT/scripts/live_runner.c" -o "$EXE" $(python3-config --embed --cflags --ldflags) \
        -Wl,-rpath,"$(python3 -c 'import sysconfig; print(sysconfig.get_config_var("LIBDIR"))')"
    codesign --force --sign - --timestamp=none \
        --entitlements "$ROOT/build/live-test-entitlements.plist" "$APP"
fi
cd "$ROOT"
# Run offline checks before sending live events.
case "$MODE" in
    --matrix|--probe|--core) python3 -m unittest discover -s tests -p 'test_pydt4.py' -v ;;
    *) python3 -m unittest discover -s tests -v ;;
esac
LOG="$ROOT/build/live-test.log"
STATUS="$ROOT/build/live-test.status"
rm -f "$LOG" "$STATUS"
case "$MODE" in
    --matrix|--probe) SUITE=live_commands.py ;;
    --core) SUITE=live_compatibility.py ;;
    *) SUITE=live_smoke.py ;;
esac
case "$MODE" in
    --matrix|--probe) set -- "$MODE" "$@" ;;
esac
open -W -n "$APP" --args "--output=$LOG" "--status=$STATUS" "--chdir=$ROOT" \
    "$ROOT/tests/$SUITE" "$@"
cat "$LOG"
[ -f "$STATUS" ] && [ "$(cat "$STATUS")" = 0 ]
