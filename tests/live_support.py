"""Explicit live-target discovery and a cross-worktree, cross-version run lock."""
import ctypes as C
from contextlib import contextmanager
import fcntl
import hashlib
import os
from pathlib import Path
import plistlib
import subprocess
import sys

LOCK_PATH = Path('/tmp') / f'pydt-devonthink-live-{os.getuid()}.lock'
LAUNCH_LOCK_PATH = Path('/tmp') / f'pydt-devonthink-launch-{os.getuid()}.lock'


@contextmanager
def live_slot(path=None):
    """Keep launcher artifacts and native events independently owned until exit."""
    path = LOCK_PATH if path is None else path
    with path.open('a') as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError(f'Another DEVONthink live run owns {path}; coordinate the live slot first') from None
        try:
            yield stream.fileno()
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


def discover(target):
    """Locate the installed/running bundle, without launching or restarting it."""
    from pydt4.objc import cls, send, nsstr, nsurl_to_path
    from pydt4.sdef import BUNDLE_IDS
    bundle_id = BUNDLE_IDS[target]
    C.CDLL('/System/Library/Frameworks/AppKit.framework/AppKit')
    running = send(cls('NSRunningApplication'), 'runningApplicationsWithBundleIdentifier:', nsstr(bundle_id), argtypes=(C.c_void_p,))
    if send(running, 'count', restype=C.c_ulong) != 1:
        raise RuntimeError(f'{target}: exactly one running instance is required; this runner never launches the target')
    process = send(running, 'objectAtIndex:', 0, argtypes=(C.c_ulong,))
    path = Path(nsurl_to_path(send(process, 'bundleURL')))
    info = plistlib.loads((path / 'Contents/Info.plist').read_bytes())
    names = ['DEVONthink.sdef'] if target == 'dt4' else ['DEVONthink 3.scriptSuite', 'DEVONthink 3.scriptTerminology']
    hashes = {name: hashlib.sha256((path / 'Contents/Resources' / name).read_bytes()).hexdigest() for name in names}
    return {'target': target, 'bundle_id': bundle_id, 'application_path': str(path),
            'devonthink_version': info['CFBundleShortVersionString'], 'devonthink_build': info['CFBundleVersion'],
            'application_pid': send(process, 'processIdentifier', restype=C.c_int), 'dictionary_sha256': hashes}


def main():
    try:
        if sys.argv[1] == '--launch':
            with live_slot(LAUNCH_LOCK_PATH) as fd:
                return subprocess.call(['/bin/sh', sys.argv[2], '--locked-launcher', str(fd), *sys.argv[3:]], pass_fds=(fd,))
        if sys.argv[1] == '--check-launch-fd':
            fd = int(sys.argv[2])
            actual, expected = os.fstat(fd), LAUNCH_LOCK_PATH.stat()
            if (actual.st_dev, actual.st_ino) != (expected.st_dev, expected.st_ino):
                raise RuntimeError('Missing inherited launcher lock descriptor')
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return 0
        raise ValueError('Expected --launch <launcher> or --check-launch-fd <fd>')
    except (RuntimeError, OSError) as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
